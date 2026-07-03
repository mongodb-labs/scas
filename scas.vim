
" Copyright 2026, MongoDB, Inc.
"
" Licensed under the Apache License, Version 2.0 (the "License");
" you may not use this file except in compliance with the License.
" You may obtain a copy of the License at
"
"   http://www.apache.org/licenses/LICENSE-2.0
"
" Unless required by applicable law or agreed to in writing, software
" distributed under the License is distributed on an "AS IS" BASIS,
" WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
" See the License for the specific language governing permissions and
" limitations under the License.

" Only load if SCAS_COLL environment variable is set
if empty($SCAS_COLL)
    finish
endif

highlight ScasChangedRegion term=bold,underline cterm=bold,underline ctermbg=58 gui=bold,underline guibg=#555500
highlight ScasTargetRegion term=bold,underline cterm=bold,underline ctermbg=63 gui=bold,underline guibg=#000055

" Initialize text properties if supported
if exists('*prop_type_add')
    " Create the ScasChanged text property type (lower priority)
    call prop_type_add('ScasChanged', {'highlight': 'ScasChangedRegion', 'combine': v:true, 'priority': 100})
    " Create the ScasTarget text property type (higher priority)
    call prop_type_add('ScasTarget', {'highlight': 'ScasTargetRegion', 'combine': v:true, 'priority': 200})
endif

" Global variable to store parsed regions by filename
let g:scas_regions = {}

" Global variable to store target node and target regions
let g:scas_target_node = ''
let g:scas_target_regions = {}
let g:scas_previous_target_node = ''

" Global variable to track active async jobs by callback function
let g:scas_active_jobs = {}

" Global variable to buffer output for async jobs
let g:scas_job_buffers = {}

function! RunScasCommand(cmd)
    " Save the original autoread
    let l:original_autoread = &autoread
    " Set autoread
    set autoread

    " Run the external command with stderr captured separately
    let l:stderr_file = tempname()
    let l:cmd_with_redirect = a:cmd . ' 2>' . shellescape(l:stderr_file)
    let l:stdout = system(l:cmd_with_redirect)
    " Capture the exit code
    let l:exit_code = v:shell_error

    " Read stderr from the temporary file
    let l:stderr = ''
    if filereadable(l:stderr_file)
        let l:stderr = join(readfile(l:stderr_file), "\n")
        " Clean up the temporary file
        call delete(l:stderr_file)
    endif

    checktime

    " Restore the original autoread
    let &autoread = l:original_autoread

    " Parse stdout for region highlighting if text properties are supported
    if exists('*prop_type_add') && !empty(l:stdout)
        call ParseAndApplyScasRegions(l:stdout)
    endif

    " Clear target regions after running the command
    if exists('*prop_type_add')
        call ClearAllScasTargetRegions()
        " Reset target node state
        let g:scas_target_node = ''
        let g:scas_previous_target_node = ''
    endif

    " Check if there are errors (stderr content or non-zero exit code)
    if !empty(l:stderr) || l:exit_code != 0
        " Build error message from stderr and exit code
        let l:error_output = l:stderr
        if l:exit_code != 0
            if !empty(l:error_output)
                let l:error_output .= "\n"
            endif
            let l:error_output .= 'Exit code: ' . l:exit_code
        endif

        " Display error output if there is any
        if !empty(l:error_output)
            " Check if the output has only one line and does not end with a newline
            if l:error_output !~ "\n$" && len(split(l:error_output, "\n")) == 1
                let l:error_output .= "\n"
            endif
            " Save the original cmdheight
            let l:original_cmdheight = &cmdheight
            " Set cmdheight to 1
            set cmdheight=1
            echohl ErrorMsg
            echo l:error_output
            echohl None
            " Restore the original cmdheight
            let &cmdheight = l:original_cmdheight
        endif
    endif
endfunction

function! ClearAllScasRegions()
    for l:fname in keys(g:scas_regions)
        let l:bufnr = bufnr(l:fname)
        if l:bufnr != -1 && buflisted(l:bufnr)
            call prop_remove({'type': 'ScasChanged', 'all': v:true, 'bufnr': l:bufnr})
        endif
    endfor

    let g:scas_regions = {}
endfunction

" Parse stdout and apply regions to appropriate buffers
function! ParseAndApplyScasRegions(stdout)
    " Clear existing regions
    call ClearAllScasRegions()

    " Parse each line of stdout
    for l:line in split(a:stdout, "\n")
        if empty(l:line)
            continue
        endif

        " Parse format: fname:line:col-endline:endcol
        " Use matchlist to handle filenames that might contain colons
        let l:match = matchlist(l:line, '^\(.\{-}\):\(\d\+\):\(\d\+\)-\(\d\+\):\(\d\+\)$')
        if empty(l:match)
            continue
        endif

        let l:fname = l:match[1]
        let l:start_line = str2nr(l:match[2])
        let l:start_col = str2nr(l:match[3])
        let l:end_line = str2nr(l:match[4])
        let l:end_col = str2nr(l:match[5])

        " Store region info
        if !has_key(g:scas_regions, l:fname)
            let g:scas_regions[l:fname] = []
        endif

        call add(g:scas_regions[l:fname], {
            \ 'start_line': l:start_line,
            \ 'start_col': l:start_col,
            \ 'end_line': l:end_line,
            \ 'end_col': l:end_col
            \ })
    endfor

    " Apply regions to currently open buffers
    call ApplyScasRegionsToOpenBuffers()
endfunction

" Validate region bounds against actual buffer content and truncate if necessary
function! ValidateRegionBounds(bufnr, region)
    " Get buffer line count using getbufinfo for reliability
    let l:buf_info = getbufinfo(a:bufnr)
    if empty(l:buf_info)
        return {}
    endif

    " Get actual line count - use loaded buffer info when available
    if a:bufnr == bufnr('%')
        let l:last_line = line('$')
    else
        " For non-current buffers, count lines from buffer content
        let l:buf_lines = getbufline(a:bufnr, 1, '$')
        let l:last_line = len(l:buf_lines)
        " Handle empty buffers
        if l:last_line == 0
            let l:last_line = 1
        endif
    endif

    " If region starts beyond file end, skip entirely
    if a:region.start_line > l:last_line
        return {}
    endif

    " Create validated region starting with original values
    let l:validated = copy(a:region)

    " Clamp end line to actual file bounds
    if l:validated.end_line > l:last_line
        let l:validated.end_line = l:last_line

        " Get the actual length of the last line
        if a:bufnr == bufnr('%')
            let l:last_line_content = getline(l:last_line)
        else
            let l:buf_lines = getbufline(a:bufnr, l:last_line, l:last_line)
            let l:last_line_content = !empty(l:buf_lines) ? l:buf_lines[0] : ''
        endif

        " Set end column to the last character + 1 (exclusive end)
        let l:validated.end_col = len(l:last_line_content) + 1
    endif

    " Ensure start line is not beyond end line
    if l:validated.start_line > l:validated.end_line
        return {}
    endif

    " Ensure start column is reasonable
    if l:validated.start_line == l:validated.end_line && l:validated.start_col >= l:validated.end_col
        return {}
    endif

    return l:validated
endfunction

" Apply stored regions to all currently open buffers
function! ApplyScasRegionsToOpenBuffers()
    for l:fname in keys(g:scas_regions)
        let l:bufnr = bufnr(l:fname)
        if l:bufnr != -1 && buflisted(l:bufnr)
            call ApplyScasRegionsToBuffer(l:bufnr, l:fname)
        endif
    endfor
endfunction

" Apply regions to a specific buffer
function! ApplyScasRegionsToBuffer(bufnr, fname)
    " Add new properties if we have regions for this file
    if has_key(g:scas_regions, a:fname)
        let l:prop_list = []
        for l:region in g:scas_regions[a:fname]
            " Validate and truncate region bounds to actual file content
            let l:validated_region = ValidateRegionBounds(a:bufnr, l:region)
            if !empty(l:validated_region)
                call add(l:prop_list, [l:validated_region.start_line, l:validated_region.start_col, l:validated_region.end_line, l:validated_region.end_col])
            endif
        endfor

        if !empty(l:prop_list)
            call prop_add_list({'type': 'ScasChanged', 'bufnr': a:bufnr}, l:prop_list)
        endif
    endif
endfunction

function! RunScas(arg)
    " Use target_node if available, otherwise fall back to position-based input
    if !empty(g:scas_target_node)
        let l:input = g:scas_target_node
    else
        " Fallback to original position-based format
        let l:buffername = bufname('%')
        let l:line = line('.')
        let l:col = col('.')
        let l:input = l:buffername . ':' . l:line . ':' . l:col
    endif

    " Construct the command string
    let l:command = 'scas run ' . a:arg . ' <<<"' . l:input . '"'

    " Execute the command
    call RunScasCommand(l:command)
endfunction

" Run scas command asynchronously and call callback with stdout
function! RunScasAsync(command, callback)
    " Get callback function name as key
    let l:callback_key = string(a:callback)

    " Cancel any existing job for this callback
    if has_key(g:scas_active_jobs, l:callback_key)
        let l:old_job = g:scas_active_jobs[l:callback_key]
        if has('job') && has('channel')
            " Vim 8+ job cancellation
            if job_status(l:old_job) == 'run'
                call job_stop(l:old_job)
            endif
        elseif has('nvim')
            " Neovim job cancellation
            call jobstop(l:old_job)
        endif
        unlet g:scas_active_jobs[l:callback_key]
    endif

    " Only use async if supported
    if has('job') && has('channel')
        " Vim 8+ async job - buffer output until job completes
        let l:job = job_start([&shell, &shellcmdflag, a:command . ' 2>/dev/null'], {
            \ 'out_cb': function('ScasBufferOutput', [l:callback_key]),
            \ 'err_cb': {channel, msg -> 0},
            \ 'exit_cb': {job, status -> ScasCleanupJob(l:callback_key, a:callback)}
            \ })
        let g:scas_active_jobs[l:callback_key] = l:job
    elseif has('nvim')
        " Neovim async job - buffer output until job completes
        let l:job = jobstart([&shell, &shellcmdflag, a:command . ' 2>/dev/null'], {
            \ 'stdout_buffered': v:false,
            \ 'on_stdout': {job, data, event -> ScasBufferNvimOutput(l:callback_key, data)},
            \ 'on_stderr': {job, data, event -> 0},
            \ 'on_exit': {job, status, event -> ScasCleanupJob(l:callback_key, a:callback)}
            \ })
        let g:scas_active_jobs[l:callback_key] = l:job
    else
        " Fallback to synchronous execution
        let l:cmd_with_redirect = a:command . ' 2>/dev/null'
        let l:stdout = system(l:cmd_with_redirect)
        call a:callback(0, l:stdout)
    endif
endfunction

" Helper function to buffer output for async jobs (Vim format)
function! ScasBufferOutput(callback_key, channel, msg)
    " Initialize buffer if it doesn't exist
    if !has_key(g:scas_job_buffers, a:callback_key)
        let g:scas_job_buffers[a:callback_key] = []
    endif

    " Append line to buffer
    call add(g:scas_job_buffers[a:callback_key], a:msg)
endfunction

" Helper function to buffer output for async jobs (Neovim format)
function! ScasBufferNvimOutput(callback_key, data)
    " Initialize buffer if it doesn't exist
    if !has_key(g:scas_job_buffers, a:callback_key)
        let g:scas_job_buffers[a:callback_key] = []
    endif

    " Neovim sends data as a list of lines, filter out empty entries
    for l:line in a:data
        if !empty(l:line)
            call add(g:scas_job_buffers[a:callback_key], l:line)
        endif
    endfor
endfunction

" Helper function to clean up finished jobs
function! ScasCleanupJob(callback_key, user_callback)
    try
        " Get buffered output if it exists
        let l:output = ''
        if has_key(g:scas_job_buffers, a:callback_key)
            let l:output = join(g:scas_job_buffers[a:callback_key], "\n")
            unlet g:scas_job_buffers[a:callback_key]
        endif

        " Call user callback with complete buffered output
        if a:user_callback != 0
            call a:user_callback(0, l:output)
        endif

        " Clean up job tracking
        if has_key(g:scas_active_jobs, a:callback_key)
            unlet g:scas_active_jobs[a:callback_key]
        endif
    catch
        " Silently ignore any errors
    endtry
endfunction

" Get target node for current cursor position (synchronous - for immediate use)
function! GetScasTargetNode()
    " Get buffer name, current line, and column
    let l:buffername = bufname('%')
    let l:line = line('.')
    let l:col = col('.')

    " Construct the command string
    let l:command = 'scas [[ _echo ' . shellescape(l:buffername . ':' . l:line . ':' . l:col) . ' // _AdjustLocs -1 -1 // _FindNode // _FirstNode ]]'

    " Run command and capture only stdout, ignore stderr/exit code
    let l:cmd_with_redirect = l:command . ' 2>/dev/null'
    let l:stdout = system(l:cmd_with_redirect)

    " Store the target node (should be single word on single line)
    let g:scas_target_node = trim(l:stdout)

    return g:scas_target_node
endfunction

" Callback for async target node retrieval
function! OnTargetNodeReceived(channel, stdout)
    let l:new_target_node = trim(a:stdout)

    " Only update if the target node has changed and is not empty
    if !empty(l:new_target_node) && l:new_target_node != g:scas_previous_target_node
        let g:scas_target_node = l:new_target_node
        let g:scas_previous_target_node = l:new_target_node

        " Apply new target highlighting (clearing happens in callback)
        call ApplyScasTargetHighlighting()
    endif
endfunction

" Get target node for current cursor position (async)
function! GetScasTargetNodeAsync()
    " Get buffer name, current line, and column
    let l:buffername = bufname('%')
    let l:line = line('.')
    let l:col = col('.')

    " Construct the command string
    let l:command = 'scas [[ _echo ' . shellescape(l:buffername . ':' . l:line . ':' . l:col) . ' // _AdjustLocs -1 -1 // _FindNode // _FirstNode ]]'

    " Run command asynchronously
    call RunScasAsync(l:command, function('OnTargetNodeReceived'))
endfunction

" Clear all existing target regions from all open buffers
function! ClearAllScasTargetRegions()
    " Clear target regions from all currently open buffers
    for l:bufnr in range(1, bufnr('$'))
        if buflisted(l:bufnr) && bufloaded(l:bufnr)
            try
                call prop_remove({'type': 'ScasTarget', 'all': v:true, 'bufnr': l:bufnr})
            catch
                " Ignore errors if buffer doesn't exist or other issues
            endtry
        endif
    endfor

    " Clear the stored target regions
    let g:scas_target_regions = {}
endfunction

" Callback for async target highlighting
function! OnTargetHighlightingReceived(channel, stdout)
    " Clear existing target regions first, then apply new ones atomically
    call ClearAllScasTargetRegions()

    " Parse stdout for target region highlighting if text properties are supported
    if exists('*prop_type_add') && !empty(a:stdout)
        call ParseAndApplyScasTargetRegions(a:stdout)
    endif
endfunction

" Get target locations and apply highlighting (async)
function! ApplyScasTargetHighlighting()
    if empty(g:scas_target_node)
        return
    endif

    " Construct the command string
    let l:command = 'scas [[ _echo ' . shellescape(g:scas_target_node) . ' // _GetLocs // _AdjustLocs 1 1 ]]'

    " Run command asynchronously
    call RunScasAsync(l:command, function('OnTargetHighlightingReceived'))
endfunction

" Parse stdout and apply target regions to appropriate buffers
function! ParseAndApplyScasTargetRegions(stdout)
    " Parse each line of stdout (same format as before)
    for l:line in split(a:stdout, "\n")
        if empty(l:line)
            continue
        endif

        " Parse format: fname:line:col-endline:endcol
        " Use matchlist to handle filenames that might contain colons
        let l:match = matchlist(l:line, '^\(.\{-}\):\(\d\+\):\(\d\+\)-\(\d\+\):\(\d\+\)$')
        if empty(l:match)
            continue
        endif

        let l:fname = l:match[1]
        let l:start_line = str2nr(l:match[2])
        let l:start_col = str2nr(l:match[3])
        let l:end_line = str2nr(l:match[4])
        let l:end_col = str2nr(l:match[5])

        " Store target region info
        if !has_key(g:scas_target_regions, l:fname)
            let g:scas_target_regions[l:fname] = []
        endif

        call add(g:scas_target_regions[l:fname], {
            \ 'start_line': l:start_line,
            \ 'start_col': l:start_col,
            \ 'end_line': l:end_line,
            \ 'end_col': l:end_col
            \ })
    endfor

    " Apply target regions to currently open buffers
    call ApplyScasTargetRegionsToOpenBuffers()
endfunction

" Apply stored target regions to all currently open buffers
function! ApplyScasTargetRegionsToOpenBuffers()
    for l:fname in keys(g:scas_target_regions)
        let l:bufnr = bufnr(l:fname)
        if l:bufnr != -1 && buflisted(l:bufnr)
            call ApplyScasTargetRegionsToBuffer(l:bufnr, l:fname)
        endif
    endfor
endfunction

" Apply target regions to a specific buffer
function! ApplyScasTargetRegionsToBuffer(bufnr, fname)
    " Remove existing target properties from this buffer
    call prop_remove({'type': 'ScasTarget', 'all': v:true, 'bufnr': a:bufnr})

    " Add new target properties if we have regions for this file
    if has_key(g:scas_target_regions, a:fname)
        let l:prop_list = []
        for l:region in g:scas_target_regions[a:fname]
            " Validate and truncate region bounds to actual file content
            let l:validated_region = ValidateRegionBounds(a:bufnr, l:region)
            if !empty(l:validated_region)
                call add(l:prop_list, [l:validated_region.start_line, l:validated_region.start_col, l:validated_region.end_line, l:validated_region.end_col])
            endif
        endfor

        if !empty(l:prop_list)
            call prop_add_list({'type': 'ScasTarget', 'bufnr': a:bufnr}, l:prop_list)
        endif
    endif
endfunction

" Handle cursor movement and update target highlighting if needed
function! OnCursorMoved()
    " Only do this if text properties are supported
    if !exists('*prop_type_add')
        return
    endif

    " Skip if buffer is not a normal file
    if &buftype != ''
        return
    endif

    " Skip if no buffer name
    if empty(bufname('%'))
        return
    endif

    try
        " Get the new target node asynchronously (comparison happens in callback)
        call GetScasTargetNodeAsync()
    catch
        " Silently ignore any errors during cursor movement
    endtry
endfunction

" Callback for async parent navigation
function! OnParentNodeReceived(channel, stdout)
    let l:parent_node = trim(a:stdout)

    " If parent exists, use it as new target node
    if !empty(l:parent_node)
        let g:scas_target_node = l:parent_node
        let g:scas_previous_target_node = l:parent_node

        " Update highlighting (clearing happens in callback)
        call ApplyScasTargetHighlighting()
    else
        " If no parent, fall back to node under cursor
        call GetScasTargetNodeAsync()
    endif
endfunction

" Navigate to parent target node on Tab (async)
function! ScasNavigateToParent()
    " Only do this if text properties are supported
    if !exists('*prop_type_add')
        return
    endif

    " Skip if buffer is not a normal file
    if &buftype != ''
        return
    endif

    " Skip if no current target node
    if empty(g:scas_target_node)
        return
    endif

    try
        " Construct the command to get parent
        let l:command = 'scas [[ _echo ' . shellescape(g:scas_target_node) . ' // _GetField --text parent ]]'

        " Run command asynchronously
        call RunScasAsync(l:command, function('OnParentNodeReceived'))
    catch
        " Silently ignore any errors
    endtry
endfunction


" Function called when a buffer is opened to apply any stored regions
function! ApplyScasRegionsOnBufEnter()
    " Set buffer options for scas files
    setlocal nomodifiable nowrite uc=0

    let l:fname = expand('%:p')
    if !empty(l:fname)
        " Apply changed regions if they exist
        if has_key(g:scas_regions, l:fname)
            call ApplyScasRegionsToBuffer(bufnr('%'), l:fname)
        endif
        " Apply target regions if they exist
        if has_key(g:scas_target_regions, l:fname)
            call ApplyScasTargetRegionsToBuffer(bufnr('%'), l:fname)
        endif
    endif
endfunction

" Get list of scas operations for tab completion
function! GetScasOperations()
    try
        " Get operations list from scas
        let l:cmd = 'scas listops --names-only --usercode 2>/dev/null'
        let l:output = system(l:cmd)

        " Parse operations into list
        if v:shell_error == 0 && !empty(trim(l:output))
            return split(trim(l:output), "\n")
        endif
    catch
    endtry

    " Return empty list if command fails
    return []
endfunction

" Get list of scas filenames
function! GetScasFilenames()
    try
        " Get filenames list from scas
        let l:cmd = 'scas ls 2>/dev/null'
        let l:output = system(l:cmd)

        " Parse filenames into list
        if v:shell_error == 0 && !empty(trim(l:output))
            return split(trim(l:output), "\n")
        endif
    catch
    endtry

    " Return empty list if command fails
    return []
endfunction

" Create autocmd pattern from scas filenames
function! GetScasFilenamePattern()
    let l:filenames = GetScasFilenames()
    if empty(l:filenames)
        return ''
    endif

    " Escape filenames for use in autocmd pattern and join with commas
    let l:escaped_names = []
    for l:fname in l:filenames
        " Escape special characters that might be in filenames
        let l:escaped = escape(l:fname, ' \*?[{,')
        call add(l:escaped_names, l:escaped)
    endfor

    if len(l:escaped_names) == 1
        return l:escaped_names[0]
    else
        return '{' . join(l:escaped_names, ',') . '}'
    endif
endfunction

function! GetScasUsageHint(operation)
    if empty(a:operation)
        return
    endif

    " Cancel any existing hint job
    call CancelScasHintJob()

    " Construct the command
    let l:command = 'scas _usageHint ' . shellescape(a:operation) . ' 2>/dev/null'

    " Start new job with consistent callback function reference
    if has('job') && has('channel')
        " Vim 8+ async job - buffer output until job completes
        let g:scas_hint_job = job_start([&shell, &shellcmdflag, l:command], {
            \ 'close_cb': function('ScasHintFinishVim'),
            \ })
    elseif has('nvim')
        " Neovim async job - buffer output until job completes
        " Initialize buffer for this hint job
        let g:scas_hint_output = []
        let g:scas_hint_job = jobstart([&shell, &shellcmdflag, l:command], {
            \ 'stdout_buffered': v:true,
            \ 'on_stdout': function('ScasHintCollectNVim'),
            \ 'on_exit': function('ScasHintFinishNVim'),
            \ })
    else
        " Fallback to synchronous execution
        let l:output = system(l:command)
        if v:shell_error == 0 && !empty(trim(l:output))
            call ShowHintPopup(l:output)
        endif
    endif
endfunction


" Helper function to cancel any running hint job
function! CancelScasHintJob()
    if g:scas_hint_job != v:null
        try
            if has('job') && has('channel')
                " Vim 8+ job cancellation
                if job_status(g:scas_hint_job) == 'run'
                    call job_stop(g:scas_hint_job)
                endif
            elseif has('nvim')
                " Neovim job cancellation
                call jobstop(g:scas_hint_job)
                " Clean up hint output buffer
                let g:scas_hint_output = []
            endif
        catch
            " Ignore errors if job doesn't exist
        endtry
        let g:scas_hint_job = v:null
    endif
endfunction

function! ScasHintFinishVim(channel)
    " Detect if the job failed or was cancelled (which causes non-zero exit status)
    let l:jobinfo = job_info(ch_getjob(a:channel))
    if l:jobinfo['exitval'] != 0
        return
    endif

    let l:buffer = []
    while ch_status(a:channel, {'part': 'out'}) == 'buffered'
        call add(l:buffer, ch_read(a:channel))
    endwhile
    let l:output = join(l:buffer, "\n")

    call ShowHintPopup(l:output)
endfunction

" Helper function to collect output for hint jobs (Neovim format)
function! ScasHintCollectNVim(job_id, data, event)
    " Neovim sends data as a list of lines with stdout_buffered: v:true
    " The data contains the complete buffered output when the job finishes
    let g:scas_hint_output = a:data
endfunction

function! ScasHintFinishNVim(job_id, exit_code, event)
    let l:output = join(g:scas_hint_output, "\n")
    let g:scas_hint_output = []
    if a:exit_code == 0
        call ShowHintPopup(l:output)
    endif
endfunction

" Global variables for popup hints
let g:scas_hint_popup = -1
let g:scas_hint_job = v:null

" Show parameter hints using popup (modern vim/neovim)
function! ShowScasHint()
    let l:cmdline = getcmdline()

    " Check if it's a Scas command with an operation (and nothing else)
    let l:match = matchlist(l:cmdline, '^\s*Scas\s\+\([A-Za-z][A-Za-z0-9_]*\)\(\s.*\)\?$')
    if len(l:match) >= 2 && !empty(l:match[1])
        let l:operation = l:match[1]
        call GetScasUsageHint(l:operation)
    else
        " Command doesn't match pattern or no operation captured, close any existing popup
        call CloseScasHintPopup()
    endif
endfunction

" Close existing hint popup
function! CloseScasHintPopup()
    " Cancel any running hint job (this fixes the race condition)
    call CancelScasHintJob()

    " Close popup if it exists
    if g:scas_hint_popup != -1
        try
            if has('nvim')
                " Neovim floating window
                if nvim_win_is_valid(g:scas_hint_popup)
                    call nvim_win_close(g:scas_hint_popup, v:true)
                endif
            else
                " Vim popup
                call popup_close(g:scas_hint_popup)
                " Force redraw to make popup disappear immediately during command line mode
                redraw
            endif
        catch
            " Ignore errors if popup was already closed
        endtry
        let g:scas_hint_popup = -1
    endif
endfunction

" Show hint in popup window
function! ShowHintPopup(input)
    try
        " Close any existing popup
        call CloseScasHintPopup()

        let l:text = trim(a:input)
        if empty(l:text)
            return
        endif

        " Split text into lines and calculate dimensions
        let l:lines = split(l:text, "\n")
        let l:height = len(l:lines)
        let l:width = 0

        " Calculate maximum width needed
        for l:line in l:lines
            let l:width = max([l:width, len(l:line)])
        endfor

        " Limit width to fit screen with some padding
        let l:width = min([l:width, &columns - 4])

        if has('nvim') && exists('*nvim_open_win')
            " Neovim floating window - position well above command line
            let l:buf = nvim_create_buf(v:false, v:true)
            call nvim_buf_set_lines(l:buf, 0, -1, v:true, l:lines)

            let l:opts = {
                \ 'relative': 'editor',
                \ 'width': l:width,
                \ 'height': l:height,
                \ 'row': &lines - l:height - 3,
                \ 'col': 7,
                \ 'style': 'minimal'
                \ }

            let g:scas_hint_popup = nvim_open_win(l:buf, v:false, l:opts)

            " Set highlight
            call nvim_win_set_option(g:scas_hint_popup, 'winhl', 'Normal:Comment')

        elseif exists('*popup_create')
            " Vim 8.1+ popup - position above command line and status line, no border
            let g:scas_hint_popup = popup_create(l:lines, {
                \ 'line': &lines - l:height - 3,
                \ 'col': 6,
                \ 'highlight': 'Function',
                \ 'border': [1,1,1,1],
                \ 'time': 0,
                \ 'wrap': 0,
                \ 'zindex': 50
                \ })
        endif
    catch
        " Silently ignore popup creation errors
        let g:scas_hint_popup = -1
    endtry
endfunction

" Tab completion function for Scas command
function! ScasComplete(ArgLead, CmdLine, CursorPos)
    " Get available operations
    let l:operations = GetScasOperations()

    " Filter operations based on what user has typed
    let l:matches = []
    for l:op in l:operations
        if empty(a:ArgLead) || l:op =~? '^' . escape(a:ArgLead, '.*[]^$\')
            call add(l:matches, l:op)
        endif
    endfor

    return l:matches
endfunction

" Set up autocmds for scas files
function! SetupScasAutocmds()
    " Clear existing scas autocmds
    augroup ScasRegionHighlight
        autocmd!
    augroup END

    if exists('*prop_type_add')
        " Get the filename pattern for scas files
        let s:scas_pattern = GetScasFilenamePattern()

        if !empty(s:scas_pattern)
            augroup ScasRegionHighlight
                autocmd!
                execute 'autocmd BufRead,BufNewFile ' . s:scas_pattern . ' call ApplyScasRegionsOnBufEnter()'
                execute 'autocmd CursorMoved,CursorMovedI ' . s:scas_pattern . ' call OnCursorMoved()'
            augroup END
        endif
    endif
endfunction

" Refresh scas filenames and autocmds
function! ScasRefresh()
    call SetupScasAutocmds()
endfunction

" Initial setup of autocmds for applying regions when files are opened
call SetupScasAutocmds()

" Set up autocmds for showing parameter hints (only if popup support available)
" Avoid race condition by using async jobs instead of system() calls from timer context
if (has('nvim') && exists('*nvim_open_win')) || exists('*popup_create')
    augroup ScasHints
        autocmd!
        autocmd CmdlineChanged : call ShowScasHint()
        autocmd CmdlineLeave : call CloseScasHintPopup()
    augroup END
endif

" Define the Scas command with tab completion
command! -nargs=1 -complete=customlist,ScasComplete Scas call RunScas(<q-args>)

" Command to manually close parameter hints
command! ScasCloseHints call CloseScasHintPopup()

" Command to refresh scas filenames and autocmds
command! ScasRefresh call ScasRefresh()

nnoremap <M-s> :Scas 
inoremap <M-s> <C-o>:Scas 

nnoremap <esc>s :Scas 
inoremap <esc>s <C-o>:Scas 

nnoremap <C-CR> :Scas 
inoremap <C-CR> <C-o>:Scas 

nnoremap <silent> <Tab> :call ScasNavigateToParent()<CR>

