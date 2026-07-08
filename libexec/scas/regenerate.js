/*
 * Copyright 2026, MongoDB, Inc.
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *   http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */

const fs = require('node:fs');
const path = require('node:path');

var pos = {};
var pos_byte = {};

var file_contents = {};

function files_pre_visit(node) {
	if (node.is_leaf) {
		let text = node.text ? node.text : '';
		//process.stdout.write(text);
		// FIXME: this is kindof dangerous, the filename needs to be santised / verified (eg. must be relative, and with no '..' components.  and no symlinks?)
		var filename = node.loc.file;
		if ( ! (filename in file_contents) ) {
			file_contents[filename] = "";
		}
		file_contents[filename] += text;
	}
}

function files_dump_contents() {
	for (var filename in file_contents) {
        if (output_dir === '-') {
            print('---------------- ' + filename + ' ----------------');

            // Print without line numbers:
            //print(file_contents[filename]);

            // Print with line numbers:
            const lines = file_contents[filename].split('\n');
            const num_lines = lines.length;
            const num_digits = String(num_lines+1).length;
            for (let i = 0; i < num_lines; i++) {
                print(`${String(i+1).padStart(num_digits, ' ')}|${lines[i]}`);
            }
        } else {
            var output_filename = output_dir + '/' + filename;
            var dir = path.dirname(output_filename)
            fs.mkdirSync(dir, { recursive: true });
            //console.log(`regenerate: Writing ${filename}`);
            // Mark a file executable only if it is an extension-less, non-dotfile
            // (checked on the basename, so nested dotfiles like shop/.classpath
            // are excluded) whose content begins with a '#!' shebang.  This
            // mirrors the parse op's logic (an extension-less file is only
            // treated as a script when it has a recognised shebang), so
            // extension-less config files (e.g. Gemfile) stay non-executable.
            const base = path.basename(filename);
            const is_executable = path.extname(filename) === ''
                && ! base.startsWith('.')
                && file_contents[filename].startsWith('#!');
            const mode = is_executable ? 0o777 : 0o666;
            fs.writeFileSync(output_filename, file_contents[filename], { mode });
        }
	}
}

function locs_pre_visit(node) {
	if ( ! (node.loc.file in pos)) {
		// first node in this file
		pos[node.loc.file] = { line: 0, col: 0 };
		pos_byte[node.loc.file] = 0;
	}
	const start_pos = structuredClone(pos[node.loc.file]);
	const start_byte = pos_byte[node.loc.file];
	if (node.text) {
		pos_byte[node.loc.file] += node.text.length;

		// count the number of newlines in node.text.  increment line by that many.  if it's > 0, then reset col to 0.
		const numNewlines = (node.text.match(/\n/g) || '').length;
		pos[node.loc.file].line += numNewlines;
		if (numNewlines > 0) {
			pos[node.loc.file].col = 0;
		}
		// find the position of the final newline in node.text (or 0 if there are none).  increment col by length-index.
		const lastNewline = node.text.lastIndexOf("\n") + 1;
		pos[node.loc.file].col += node.text.length - lastNewline;
	}
	return { start_pos, start_byte };
}

function locs_post_visit(pre_info, node) {
	const end_pos = structuredClone(pos[node.loc.file]);
	const end_byte = pos_byte[node.loc.file];
	// FIXME: check for error
	// FIXME: bulk update
	// FIXME: do it as part of the txn with the rest of the earlier ops that caused it to be needed
	coll.updateOne({_id: node._id}, { "$set": { "loc.start_byte": pre_info.start_byte, "loc.end_byte": end_byte, "loc.start": pre_info.start_pos, "loc.end": end_pos, } } );
}

function locs_post_visit_local(pre_info, node) {
	const end_pos = structuredClone(pos[node.loc.file]);
	const end_byte = pos_byte[node.loc.file];
    node.loc.start_byte = pre_info.start_byte;
    node.loc.end_byte = end_byte;
    node.loc.start = pre_info.start_pos;
    node.loc.end = end_pos;
}

function tree_pre_visit(node, indent, isFinalChild, isRoot) {
	var info = [];

	info.push(`${node.type}`);

	if ( ! node.parent) {
		info.push(node.loc.file);
	}

	if (node.text !== node.type && node.text !== null) {
		var escapedText = JSON.stringify(node.text);
		escapedText = escapedText.slice(1, -1);
		info.push(`'${escapedText}'`);
	}
	info.push(`${node.loc.start ? node.loc.start.line : '?'}:${node.loc.start ? node.loc.start.col : '?'}-${node.loc.end ? node.loc.end.line : '?'}:${node.loc.end ? node.loc.end.col : '?'} ${'start_byte' in node.loc ? node.loc.start_byte : '?'}-${'end_byte' in node.loc ? node.loc.end_byte : '?'}`);
	info.push(node._id);
	if (node.declarations) {
		info.push(`decls:${node.declarations}`);
	}
	if (node.references && node.references.length > 0) {
		info.push(`refs:${node.references}`);
	}

	if (isRoot) {
		print();
		print(info.join(' '));
	} else {
		print(indent + (isFinalChild ? "└─ " : "├─ ") + info.join(' '));
	}
}

var walk_tree_seen_ids = {};
function walk_tree(node, pre_visit, post_visit, indent = '', isFinalChild = true, isRoot = true) {
    if (isRoot) {
        walk_tree_seen_ids = {};
    }
    if (walk_tree_seen_ids[node._id]) {
        process.stdout.write(`ERROR: CYCLE DETECTED for id ${node._id}\n`);
        process.stderr.write(`ERROR: CYCLE DETECTED for id ${node._id}\n`);
        exit(1);
    }
    walk_tree_seen_ids[node._id] = 1;

	if (pre_visit) {
		var pre_info = pre_visit(node, indent, isFinalChild, isRoot);
	}

	//print(node.children);
	//print(Array.from(node.children));
	//var child_nodes = coll.find( { _id: { $in: Array.from(node.children) } } ).toArray();
	//// FIXME: sort the array to match node.children
	//for (var child in child_nodes) {
	//	walk_tree(child, leaf_fn);
	//}

	// FIXME: it should be possible to use $in to grab all the child nodes in one go
	var i = 0;
	for (var child of node.children) {
		var child_node = coll.findOne( { _id: child } );

		var newIndent = (isFinalChild ? '   ' : '│  ');
		if (isRoot) {
			newIndent = '';
		}
		walk_tree(child_node, pre_visit, post_visit, indent + newIndent, (i === node.children.length - 1), false);
		i++;
	}

	if (post_visit) {
		post_visit(pre_info, node, indent, isFinalChild, isRoot);
	}
}

var walk_tree_local_seen_ids = {};
function walk_tree_local(all_nodes, node, pre_visit, post_visit, indent = '', isFinalChild = true, isRoot = true) {
    if (isRoot) {
        walk_tree_local_seen_ids = {};
    }
    if (walk_tree_local_seen_ids[node._id]) {
        process.stdout.write(`ERROR: CYCLE DETECTED for id ${node._id}\n`);
        process.stderr.write(`ERROR: CYCLE DETECTED for id ${node._id}\n`);
        exit(1);
    }
    walk_tree_local_seen_ids[node._id] = 1;

	if (pre_visit) {
		var pre_info = pre_visit(node, indent, isFinalChild, isRoot);
	}

	//print(node.children);
	//print(Array.from(node.children));
	//var child_nodes = coll.find( { _id: { $in: Array.from(node.children) } } ).toArray();
	//// FIXME: sort the array to match node.children
	//for (var child in child_nodes) {
	//	walk_tree(child, leaf_fn);
	//}

	// FIXME: it should be possible to use $in to grab all the child nodes in one go
	var i = 0;
	for (var child of node.children) {
		//var child_node = coll.findOne( { _id: child } );
		var child_node = all_nodes[child];

		var newIndent = (isFinalChild ? '   ' : '│  ');
		if (isRoot) {
			newIndent = '';
		}
		//walk_tree(child_node, pre_visit, post_visit, indent + newIndent, (i === node.children.length - 1), false);
		walk_tree_local(all_nodes, child_node, pre_visit, post_visit, indent + newIndent, (i === node.children.length - 1), false);
		i++;
	}

	if (post_visit) {
		post_visit(pre_info, node, indent, isFinalChild, isRoot);
	}
}

//print("filenames", filenames);
var relevantFilesQuery = {};
if (filenames.length > 0) {
    relevantFilesQuery["loc.file"] = { $in: filenames.split(" ") };
} else {
    relevantFilesQuery["loc.file"] = { $ne: null };
}
//print("relevantFilesQuery", relevantFilesQuery);

function getAllNodes() {
    var nodes = {};

    // With larger collections, collscan is much faster than graphLookup.

    //var start = Date.now();
    coll.aggregate( [
    { $match: relevantFilesQuery },
    ] ).forEach(node => nodes[node._id] = node);
    //var end = Date.now();
    //var diff = end - start;
    //print("getAllNodes:", diff/1000, "secs");

    return nodes;
}


//var coll = db.test1a;
//var coll = db.test1b5;
var coll = db.getCollection(coll_name);

var allNodes;

if (do_files) {
    // the agg dfs below will infinitely recurse if there are cycles.
    // so we need to check for cycles ahead of time.
    if ( ! allNodes) {
        allNodes = getAllNodes();
    }

    Object.values(allNodes).filter(node => !Object.hasOwn(node, "parent") || node.parent === null).forEach( root_node => walk_tree_local(allNodes, root_node, files_pre_visit));
    files_dump_contents();
}

if (do_locs) {
    // What's the point of having a nice database, with a nice(ish) query language, when doing anything non-trivial
    // (like this DFS) in a performant way requires doing stupid garbage like this?

    // Method 1: Uses the database the intended way, but many point lookups and updates.  Slow.
    //coll.find( { parent: null, ...relevantFilesQuery } ).forEach( root_node => walk_tree(root_node, locs_pre_visit, locs_post_visit));

    // Method 2: Suck down all the nodes from the database into memory, then process them locally, then dump everything
    // back into the database.  Faster than method 1, but not that much faster, and definitely stupider.
    if ( ! allNodes) {
        allNodes = getAllNodes();
    }
    //coll.find( { parent: null, ...relevantFilesQuery } ).forEach( root_node => walk_tree_local(allNodes, allNodes[root_node._id], locs_pre_visit, locs_post_visit_local));
    //Object.values(allNodes).filter(node => !Object.hasOwn(node, "parent") || node.parent === null).forEach( root_node => walk_tree_local(allNodes, allNodes[root_node._id], locs_pre_visit, locs_post_visit_local));
    Object.values(allNodes).filter(node => !Object.hasOwn(node, "parent") || node.parent === null).forEach( root_node => walk_tree_local(allNodes, root_node, locs_pre_visit, locs_post_visit_local));
    // Bulk update all the nodes back into the database.
    // It's annoying that there's no simple(r) way of doing this.
    var results = coll.bulkWrite( Object.values(allNodes).map(node => {
        return {
            replaceOne: {
                filter: { _id: node._id },
                replacement: node,
            }
        };
        }), { ordered: false } );
    // FIXME: check results
    //printjson(results);
    if (results.modifiedCount == 0) {
        process.stderr.write("WARNING: no source code changes occurred, this may be unexpected\n");
    } else {
        // FIXME: this could maybe be reinstated behind a --verbose flag or something
        //process.stderr.write(`Info: ${results.modifiedCount} source code AST nodes were modified\n`);
    }
}

// Need to fully do locs before doing tree, otherwise will show stale output, which will be very confusing.
if (do_tree) {
	// FIXME: convert to using allNodes?
	coll.find( { parent: null, ...relevantFilesQuery } ).forEach( root_node => walk_tree(root_node, tree_pre_visit));
}

