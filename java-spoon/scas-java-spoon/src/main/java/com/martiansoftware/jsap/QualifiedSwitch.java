package com.martiansoftware.jsap;

/** Stub for JSAP QualifiedSwitch. */
public final class QualifiedSwitch extends FlaggedOption {

    public QualifiedSwitch(String id) { super(id); }
    public QualifiedSwitch(String id, StringParser stringParser, String defaultValue,
            boolean required, char shortFlag, String longFlag, String help) { super(id, stringParser, defaultValue, required, shortFlag, longFlag, help); }
    public QualifiedSwitch(String id, StringParser stringParser, String defaultValue,
            boolean required, char shortFlag, String longFlag) { super(id, stringParser, defaultValue, required, shortFlag, longFlag); }

    @Override
    public String getSyntax() { return ""; }
}
