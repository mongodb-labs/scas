package com.martiansoftware.jsap.stringparsers;

import com.martiansoftware.jsap.ParseException;
import com.martiansoftware.jsap.PropertyStringParser;

/** Stub for JSAP FileStringParser. */
public class FileStringParser extends PropertyStringParser {
    public static final String MUSTBEFILE = "mustBeFile";
    public static final String MUSTBEDIRECTORY = "mustBeDirectory";
    public static final String MUSTEXIST = "mustExist";
    public static FileStringParser getParser() { return new FileStringParser(); }
    public FileStringParser() {}
    public FileStringParser setMustBeDirectory(boolean mustBeDirectory) { return this; }
    public FileStringParser setMustBeFile(boolean mustBeFile) { return this; }
    public FileStringParser setMustExist(boolean mustExist) { return this; }
    public boolean mustBeDirectory() { return false; }
    public boolean mustBeFile() { return false; }
    public boolean mustExist() { return false; }
    @Override public Object parse(String arg) throws ParseException { return null; }
}
