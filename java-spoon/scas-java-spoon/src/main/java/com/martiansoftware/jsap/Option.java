package com.martiansoftware.jsap;

/** Stub for JSAP Option. */
public abstract class Option extends Parameter {

    protected Option(String id) { super(id); }

    public final boolean isList() { return false; }
    public final char getListSeparator() { return ';'; }
    public final boolean required() { return false; }
    public final StringParser getStringParser() { return null; }
}
