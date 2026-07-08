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

package com.mongodb.mdbr.scas;

import spoon.SpoonModelBuilder;
import spoon.reflect.*;
import spoon.reflect.cu.*;
import spoon.reflect.cu.position.*;
import spoon.reflect.code.*;
import spoon.reflect.declaration.*;
import spoon.reflect.factory.Factory;
import spoon.reflect.factory.FactoryImpl;
import spoon.reflect.reference.*;
import spoon.reflect.visitor.*;
import spoon.support.DefaultCoreFactory;
import spoon.support.StandardEnvironment;
import spoon.support.compiler.FileSystemFile;
import spoon.support.compiler.FileSystemFolder;
import spoon.support.compiler.jdt.JDTBasedSpoonCompiler;

import com.mongodb.*;
import com.mongodb.bulk.*;
import com.mongodb.client.*;
import com.mongodb.client.model.*;
import com.mongodb.client.result.*;
import org.bson.Document;
import org.bson.conversions.Bson;

import java.util.*;
import java.util.stream.*;
import java.io.*;

public class App {
    private Factory factory;
    private SpoonModelBuilder modelBuilder;
    private MongoClient mongoClient;
    private MongoDatabase mongoDatabase;
    private MongoCollection<Document> mongoCollection;
    private List<String> fileSources = new LinkedList<>();

    private static boolean verboseEnabled = System.getenv("SCAS_JAVA_VERBOSE") != null;

    private static void verbose(String message) {
        if (verboseEnabled) {
            System.err.println(message);
        }
    }

    private static void verbose() {
        if (verboseEnabled) {
            System.err.println();
        }
    }

    public static void main(String[] args) {
        App app = new App();
        app.init();
        app.addFileSources(args);
        app.run();
        app.stop();

        // the mongo connection threads are hanging around, and i don't know or care why
        System.exit(0);
    }

    public void init() {
        String dbUrl = System.getenv("SCAS_DB");
        if (dbUrl == null) {
            dbUrl = "mongodb://localhost/scas";
        }
        String collectionName = System.getenv("SCAS_COLL");
        if (collectionName == null) {
            throw new IllegalArgumentException("Environment variable SCAS_COLL must be set.");
        }

        mongoClient = MongoClients.create(dbUrl);
        mongoDatabase = mongoClient.getDatabase(new ConnectionString(dbUrl).getDatabase());
        mongoCollection = mongoDatabase.getCollection(collectionName);

        // Build Spoon model without Launcher (avoids JSAP dependency).
        factory = new FactoryImpl(new DefaultCoreFactory(), new StandardEnvironment());
        factory.getEnvironment().setNoClasspath(true);
        factory.getEnvironment().setComplianceLevel(11);
        factory.getEnvironment().setCommentEnabled(true);
        modelBuilder = new JDTBasedSpoonCompiler(factory);
        modelBuilder.setBinaryOutputDirectory(new File(System.getProperty("java.io.tmpdir"), "scas-spoon-classes"));
    }

    public void addFileSources(String[] fileSources) {
        for (int i = 0; i < fileSources.length; i++) {
            String absPath = fileSources[i];
            try  {
                absPath = new File(fileSources[i]).getCanonicalPath() + "/";  // FIXME handle dirs properly
            } catch (IOException e) {
                verbose("WARNING: Unable to canonicalize file source \"" + fileSources[i] + "\"");
            }
            verbose("Adding " + fileSources[i] + " " + absPath);
            File file = new File(fileSources[i]);
            if (file.isDirectory()) {
                modelBuilder.addInputSource(new FileSystemFolder(file));
            } else {
                modelBuilder.addInputSource(new FileSystemFile(file));
            }
            this.fileSources.add(absPath);
        }
    }

    public void run() {
        modelBuilder.build();

        ReferenceVisitor v = new ReferenceVisitor();
        CtModel model = factory.getModel();
        verbose();
        model.getRootPackage().accept(v);
        v.finishup();
    }

    public void stop() {
        mongoClient.close();
    }

    static class Op {
        public static class Output {
            private final String result;

            public Output(String result) {
                this.result = result;
            }

            @Override
            public String toString() {
                return result;
            }

            public List<String[]> parsed() {
                List<String[]> parsedOutput = new ArrayList<>();
                String[] lines = result.split("\n");
                for (String line : lines) {
                    parsedOutput.add(line.split(" "));
                }
                return parsedOutput;
            }

            public String[] getLine(int lineNum) {
                String[] lines = result.split("\n");
                if (lineNum >= lines.length) {
                    return null;
                }
                return lines[lineNum].split(" ");
            }

            public String get(int lineNum, int wordNum) {
                var words = getLine(lineNum);
                if (wordNum >= words.length) {
                    return null;
                }
                return words[wordNum];
            }
        }

        private static class Command {
            private final String program;
            private final List<String> args;

            public Command(String program, String... args) {
                this.program = program;
                this.args = List.of(args);
            }

            public String run(String input) throws Exception {
                ProcessBuilder processBuilder = new ProcessBuilder();
                processBuilder.command(program);
                processBuilder.command().addAll(args);

                Process process = processBuilder.start();

                //System.err.println("running op " + (args.size() > 0 ? args.get(0) : program) + " with input: \"" + input + "\"");

                // Containers for output and errors from concurrent threads
                final StringBuilder output = new StringBuilder();
                final StringBuilder errorOutput = new StringBuilder();
                final Exception[] exceptions = new Exception[3]; // For stdin, stdout, stderr threads

                // Thread for writing to stdin
                Thread stdinThread = new Thread(() -> {
                    try {
                        if (input != null && !input.isEmpty()) {
                            try (OutputStream os = process.getOutputStream()) {
                                os.write(input.getBytes());
                                os.flush();
                            }
                        } else {
                            // Close stdin immediately if no input to send
                            process.getOutputStream().close();
                        }
                    } catch (Exception e) {
                        exceptions[0] = e;
                    }
                });

                // Thread for reading stdout
                Thread stdoutThread = new Thread(() -> {
                    try (BufferedReader reader = new BufferedReader(new InputStreamReader(process.getInputStream()))) {
                        String line;
                        while ((line = reader.readLine()) != null) {
                            synchronized (output) {
                                output.append(line).append("\n");
                            }
                        }
                    } catch (Exception e) {
                        exceptions[1] = e;
                    }
                });

                // Thread for reading stderr
                Thread stderrThread = new Thread(() -> {
                    try (BufferedReader reader = new BufferedReader(new InputStreamReader(process.getErrorStream()))) {
                        String line;
                        while ((line = reader.readLine()) != null) {
                            synchronized (errorOutput) {
                                errorOutput.append(line).append("\n");
                            }
                        }
                    } catch (Exception e) {
                        exceptions[2] = e;
                    }
                });

                // Start all threads
                stdinThread.start();
                stdoutThread.start();
                stderrThread.start();

                // Wait for process to complete
                int exitCode = process.waitFor();

                // Wait for all I/O threads to complete
                stdinThread.join();
                stdoutThread.join();
                stderrThread.join();

                // Check for any exceptions from the threads
                for (int i = 0; i < exceptions.length; i++) {
                    if (exceptions[i] != null) {
                        throw new RuntimeException("Exception in I/O thread " + i, exceptions[i]);
                    }
                }

                // Handle non-zero exit codes
                if (exitCode != 0) {
                    String errorString = errorOutput.toString();
                    throw new RuntimeException("op " + (args.size() > 0 ? args.get(0) : program) + " exited with code " + exitCode + " and stderr " + errorString);
                }

                return output.toString();
            }
        }

        public static class Pipeline {
            private String input;
            private final List<Command> commands = new ArrayList<>();

            public Pipeline input(String input) {
                this.input = input;
                return this;
            }

            public Pipeline cmd(String program, String... args) {
                commands.add(new Command(program, args));
                return this;
            }

            // https://stackoverflow.com/questions/2925153/can-i-pass-an-array-as-arguments-to-a-method-with-variable-arguments-in-java/2926653#2926653
            static <T> T[] prepend(T firstElement, T[] arr) {
                final int N = arr.length;
                arr = java.util.Arrays.copyOf(arr, N+1);
                System.arraycopy(arr, 0, arr, 1, N);
                arr[0] = firstElement;
                return arr;
            }

            public Pipeline op(String op, String... args) {
                return cmd("scas", prepend(op, args));
            }

            public Output run() throws Exception {
                String currentInput = input;
                // FIXME: ProcessBuilder.startPipeline() is the way to go here
                for (Command command : commands) {
                    currentInput = command.run(currentInput);
                }
                return new Output(currentInput);
            }

            public Output result() throws Exception {
                return run();
            }

            public String asString() throws Exception {
                return result().toString();
            }

            public List<String[]> parsed() throws Exception {
                return result().parsed();
            }

            public String[] getLine(int lineNum) throws Exception {
                return result().getLine(lineNum);
            }

            public String get(int lineNum, int wordNum) throws Exception {
                return result().get(lineNum, wordNum);
            }
        }

        public static Pipeline New() {
            return new Pipeline();
        }

        public static Pipeline input(String input) {
            return New().input(input);
        }

        public static Pipeline op(String op, String... args) {
            return New().op(op, args);
        }
    }

    class Loc {
        public SourcePosition pos;
        public int adjustStartLine = 0;
        public int adjustStartCol = 0;
        public int adjustEndLine = 0;
        public int adjustEndCol = 0;

        public Loc(SourcePosition pos) {
            this.pos = pos;
        }

        public boolean isValid() {
            return pos.isValidPosition();
        }

        public String getFilename() {
            File file = pos.getFile();
            if (file == null) {
                return "<unknown>";
            }
            String filename = file.getPath();
            for (String fileSource : fileSources) {
                if (filename.startsWith(fileSource)) {
                    filename = filename.substring(fileSource.length());
                    break;
                }
            }
            return filename;
        }

        public int getStartLine() {
            return pos.getLine() - 1 + adjustStartLine;
        }

        public int getStartCol() {
            return pos.getColumn() - 1 + adjustStartCol;
        }

        public int getEndLine() {
            return pos.getEndLine() - 1 + adjustEndLine;
        }

        public int getEndCol() {
            // looks like spoon's end positions are inclusive, not exclusive.
            // so we shouldn't subtract 1 from them.
            return pos.getEndColumn() + adjustEndCol;
        }

        @Override
        public String toString() {
            if ( ! isValid()) {
                return "<invalid>";
            }
            return getFilename() + ":" + getStartLine() + ":" + getStartCol() + "-" + getEndLine() + ":" + getEndCol();
        }
    }

    class ReferenceVisitor extends CtScanner {

        List<String> invocationLocs = new LinkedList<>();
        List<String> invocationDeclarationLocs = new LinkedList<>();
        List<String> variableAccessLocs = new LinkedList<>();
        List<String> variableAccessDeclarationLocs = new LinkedList<>();
        List<String> typeRefLocs = new LinkedList<>();
        List<String> typeRefDeclarationLocs = new LinkedList<>();

        List<WriteModel<Document>> operations = new ArrayList<>();

        @Override
        public <T> void visitCtMethod(CtMethod<T> method) {
            String methodName = method.getSimpleName();
            verbose("CtMethod " + methodName + " " + getLoc(method));
            verbose();
            super.visitCtMethod(method);
        }

        @Override
        public <T> void visitCtInvocation(CtInvocation<T> invocation) {
            CtExecutableReference<T> reference = invocation.getExecutable();
            CtExecutable<T> declaration = reference.getDeclaration();
            String methodName = reference.getSimpleName();
            verbose("CtInvocation " + methodName + " " + getLoc(invocation));

            if (declaration == null) {
                verbose("    no known declaration, so nothing to do");

            } else {
                verbose("    declaration " + getLoc(declaration));

                invocationLocs.add(getLoc(invocation).toString());
                invocationDeclarationLocs.add(getLoc(declaration).toString());
            }

            verbose();
            super.visitCtInvocation(invocation);
        }

        @Override
        public <T> void visitCtVariableRead(CtVariableRead<T> variableRead) {
            handleVariableAccess(variableRead);
            super.visitCtVariableRead(variableRead);
        }

        @Override
        public <T> void visitCtVariableWrite(CtVariableWrite<T> variableWrite) {
            handleVariableAccess(variableWrite);
            super.visitCtVariableWrite(variableWrite);
        }

        private <T> void handleVariableAccess(CtVariableAccess<T> variableAccess) {
            CtVariableReference<T> reference = variableAccess.getVariable();
            CtVariable<T> declaration = reference.getDeclaration();
            String variableName = reference.getSimpleName();
            verbose("CtVariableAccess " + variableName + " " + getLoc(variableAccess));

            if (declaration == null) {
                verbose("    no known declaration, so nothing to do");

            } else {
                // Ok, so, i consider this to be a spoon bug that requires working around.
                // For local variable declarations, the end source position is off-by-one, it is too long and
                // includes the trailing semicolon/comma.  This doesn't really make sense, and it makes finding
                // this source range in tree-sitter resolve to the local_variable_declaration node, which is too
                // high in the tree (eg. it could be declaring multiple variables).
                // So, in this specific case (local variable declaration), modify the source end column by
                // subtracting 1.
                // Then the range will match tree-sitter's `variable_declarator` node.
                // Either just use that directly for the references/declarations fields, or descend into it
                // to get the `identifier` node and use that.
                // I think I prefer the former.  It's cleaner and more elegant.  But either way has quirks.
                var declarationLoc = getLoc(declaration);
                try {
                    CtLocalVariable localVarDeclaration = (CtLocalVariable) declaration;
                    declarationLoc.adjustEndCol--;
                } catch (ClassCastException ignored) {
                }

                verbose("    declaration " + declarationLoc);

                variableAccessLocs.add(getLoc(variableAccess).toString());
                variableAccessDeclarationLocs.add(declarationLoc.toString());
            }

            verbose();
        }

        @Override
        public <T> void visitCtTypeReference(CtTypeReference<T> reference) {
            handleTypeReference(reference, getLoc(reference));
            super.visitCtTypeReference(reference);
        }

        @Override
        public <T> void visitCtConstructorCall(CtConstructorCall<T> constructorCall) {
            // For `new X(...)`, the use site is the whole constructor-call expression
            // (tree-sitter's object_creation_expression), but it resolves to the type X's
            // declaration.  Use the constructor-call position as the reference loc rather
            // than the nested type reference, whose position can be implicit/invalid.
            handleTypeReference(constructorCall.getType(), getLoc(constructorCall));
            super.visitCtConstructorCall(constructorCall);
        }

        private <T> void handleTypeReference(CtTypeReference<T> reference, Loc useSiteLoc) {
            if (reference == null || reference.isImplicit()) {
                return;
            }
            if ( ! useSiteLoc.isValid()) {
                return;
            }

            String typeName = reference.getSimpleName();
            verbose("CtTypeReference " + typeName + " " + useSiteLoc);

            CtType<T> declaration = reference.getDeclaration();
            if (declaration == null) {
                // Not in the analyzed sources (e.g. JDK/library type), so there is no
                // in-repo declaration node to link to.
                verbose("    no known declaration, so nothing to do");
                return;
            }

            Loc declarationLoc = getTypeNameLoc(declaration);
            if ( ! declarationLoc.isValid()) {
                verbose("    declaration has no valid position, so nothing to do");
                return;
            }

            verbose("    declaration " + declarationLoc);

            typeRefLocs.add(useSiteLoc.toString());
            typeRefDeclarationLocs.add(declarationLoc.toString());

            verbose();
        }

        // Build a Loc spanning just the *name* identifier token of a type declaration
        // (e.g. `Delivery` in `class Delivery { ... }`), rather than the whole
        // declaration.  This lets _FindNode ascend from the name token to the
        // class_declaration/interface_declaration container, matching enrich-lsp.
        private Loc getTypeNameLoc(CtType<?> type) {
            SourcePosition pos = type.getPosition();
            if (pos != null && pos.isValidPosition() && pos instanceof CompoundSourcePosition) {
                CompoundSourcePosition cp = (CompoundSourcePosition) pos;
                CompilationUnit cu = cp.getCompilationUnit();
                SourcePosition namePos = factory.Core().createSourcePosition(
                    cu, cp.getNameStart(), cp.getNameEnd(), cu.getLineSeparatorPositions());
                return new Loc(namePos);
            }
            // Fallback: use the whole declaration position.
            return getLoc(type);
        }

        private void updateNode(String id, Bson update) {
            // FIXME: check that id is sensible (not null, not empty)?
            verbose("        updating id: " + id + " with " + update);
            operations.add(new UpdateOneModel<>(Filters.eq("_id", id), update));
        }

        public void processRefsAndDeclsIds(List<String[]> refsIds, List<String[]> declsIds) {
            var refsIdsIter = refsIds.iterator();
            var declsIdsIter = declsIds.iterator();
            while (refsIdsIter.hasNext() && declsIdsIter.hasNext()) {
                var thisRefsIds = refsIdsIter.next();
                var thisDeclsIds = declsIdsIter.next();
                for (int ri = 0; ri < thisRefsIds.length; ri++) {
                    for (int di = 0; di < thisDeclsIds.length; di++) {
                        var refsId = thisRefsIds[ri];
                        var declsId = thisDeclsIds[di];
                        if (refsId != null && refsId != "" && declsId != null && declsId != "") {
                            verbose("    refsId: " + refsId);
                            verbose("    declsId: " + declsId);
                            updateNode(refsId, Updates.addToSet("declarations", declsId));
                            updateNode(declsId, Updates.addToSet("references", refsId));
                        }
                    }
                }
            }
        }

        public void finishup() {
            try {
                if (invocationLocs.size() > 0 && invocationDeclarationLocs.size() > 0) {
                    verbose("  getting " + invocationLocs.size() + " invocationIds...");
                    var invocationIds = Op
                        .input(String.join("\n", invocationLocs))
                        .op("_FindNode")
                        .op("_FilterNodes", "lang", "java")
                        .op("_FirstMatchingNode", "type", "method_invocation") // FIXME: CtInvocation's underlying CtExecutable (ie. the declaration) can also be a constructor, which could be a different type (object_creation_expression?).  and maybe there are even more types, eg. for invoking lambdas?
                        .parsed();

                    verbose("  getting " + invocationDeclarationLocs.size() + " invocationDeclarationIds...");
                    var invocationDeclarationIds = Op
                        .input(String.join("\n", invocationDeclarationLocs))
                        .op("_FindNode")
                        .op("_FilterNodes", "lang", "java")
                        .op("_FirstMatchingNode", "type", "method_declaration")  // FIXME: CtInvocation's underlying CtExecutable (ie. the declaration) can also be a constructor, which could be a different type.  and maybe there are even more types, eg. for lambdas?
                        .parsed();

                    processRefsAndDeclsIds(invocationIds, invocationDeclarationIds);
                }

                if (variableAccessLocs.size() > 0 && variableAccessDeclarationLocs.size() > 0) {
                    verbose("  getting " + variableAccessLocs.size() + " variableAccessIds...");
                    var variableAccessIds = Op
                        .input(String.join("\n", variableAccessLocs))
                        .op("_FindNode")
                        .op("_FilterNodes", "lang", "java")
                        .op("_FirstMatchingNode", "type", "identifier")
                        .parsed();

                    verbose("  getting " + variableAccessDeclarationLocs.size() + " variableAccessDeclarationIds...");
                    var variableAccessDeclarationIds = Op
                        .input(String.join("\n", variableAccessDeclarationLocs))
                        .op("_FindNode")
                        .op("_FilterNodes", "lang", "java")
                        .op("_FirstMatchingNode", "type", "identifier", "variable_declarator")
                        .parsed();

                    processRefsAndDeclsIds(variableAccessIds, variableAccessDeclarationIds);
                }

                if (typeRefLocs.size() > 0 && typeRefDeclarationLocs.size() > 0) {
                    verbose("  getting " + typeRefLocs.size() + " typeRefIds...");
                    var typeRefIds = Op
                        .input(String.join("\n", typeRefLocs))
                        .op("_FindNode")
                        .op("_FilterNodes", "lang", "java")
                        .op("_FirstMatchingNode", "type", "identifier", "type_identifier", "object_creation_expression")
                        .parsed();

                    verbose("  getting " + typeRefDeclarationLocs.size() + " typeRefDeclarationIds...");
                    var typeRefDeclarationIds = Op
                        .input(String.join("\n", typeRefDeclarationLocs))
                        .op("_FindNode")
                        .op("_FilterNodes", "lang", "java")
                        .op("_FirstMatchingNode", "type", "class_declaration")
                        .parsed();

                    processRefsAndDeclsIds(typeRefIds, typeRefDeclarationIds);
                }

                if (operations.size() > 0) {
                    verbose("updating database...");
                    BulkWriteResult result = mongoCollection.bulkWrite(operations, new BulkWriteOptions().ordered(false));
                    verbose("result: " + result);
                    if (result.getMatchedCount() != operations.size()) {
                        verbose("ERROR unable to find at least one node");
                    }
                    // no need to check modifiedCount.  if the update didn't cause the node to be modified, that's alright.
                }

            } catch (Exception e) {
                // FIXME blerghhhhhhhhhhhhhhhh
                //e.printStackTrace();
                System.err.println("enrich-java: Unknown error occurred. Enable stack trace printing and re-run to determine where/why.  Aborting.");
                System.exit(1);
            }
        }

        private Loc getLoc(CtElement element) {
            return new Loc(element.getPosition());
        }

    }

}
