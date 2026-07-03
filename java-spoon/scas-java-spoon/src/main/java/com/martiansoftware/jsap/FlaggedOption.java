package com.martiansoftware.jsap;

/** Stub for JSAP FlaggedOption. */
public class FlaggedOption extends Option implements Flagged {

    public FlaggedOption(String id) { super(id); }
    public FlaggedOption(String id, StringParser stringParser, String defaultValue,
            boolean required, char shortFlag, String longFlag, String help) { super(id); }
    public FlaggedOption(String id, StringParser stringParser, String defaultValue,
            boolean required, char shortFlag, String longFlag) { super(id); }

    @Override public char getShortFlag() { return 0; }
    @Override public Character getShortFlagCharacter() { return null; }
    @Override public String getLongFlag() { return null; }

    public FlaggedOption setShortFlag(char shortFlag) { return this; }
    public FlaggedOption setLongFlag(String longFlag) { return this; }
    public FlaggedOption setUsageName(String usageName) { return this; }
    public FlaggedOption setAllowMultipleDeclarations(boolean allowMultipleDeclarations) { return this; }
    public boolean allowMultipleDeclarations() { return false; }
    public String getSyntax() { return ""; }
    public FlaggedOption setList(boolean isList) { return this; }
    public FlaggedOption setListSeparator(char listSeparator) { return this; }
    public FlaggedOption setRequired(boolean required) { return this; }
    public FlaggedOption setDefault(String[] defaultValues) { return this; }
    public FlaggedOption setDefault(String defaultValue) { return this; }
    public FlaggedOption setStringParser(StringParser stringParser) { return this; }
}
