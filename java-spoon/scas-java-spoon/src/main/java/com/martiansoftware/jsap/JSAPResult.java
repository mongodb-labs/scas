package com.martiansoftware.jsap;

import java.io.File;
import java.util.Iterator;

/** Stub for JSAP JSAPResult. */
public class JSAPResult {

    public JSAPResult(JSAP jsap) {}

    public boolean success() { return true; }
    public boolean getBoolean(String id) { return false; }
    public String getString(String id) { return null; }
    public File getFile(String id) { return null; }
    public int getInt(String id) { return 0; }
    public boolean contains(String id) { return false; }
    public Iterator getErrorMessageIterator() { return null; }
}
