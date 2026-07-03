package com.martiansoftware.jsap;

/** Stub for JSAP UnflaggedOption. */
public final class UnflaggedOption extends Option {

    public UnflaggedOption(String id) { super(id); }
    public UnflaggedOption(String id, StringParser stringParser, String defaultValue,
            boolean required, boolean greedy, String help) { super(id); }
    public UnflaggedOption(String id, StringParser stringParser, String defaultValue,
            boolean required, boolean greedy) { super(id); }
    public UnflaggedOption(String id, StringParser stringParser, boolean required, String help) { super(id); }

    public UnflaggedOption setGreedy(boolean greedy) { return this; }
    public UnflaggedOption setUsageName(String usageName) { return this; }
    public boolean isGreedy() { return false; }
    public String getSyntax() { return ""; }
    public UnflaggedOption setList(boolean isList) { return this; }
    public UnflaggedOption setListSeparator(char listSeparator) { return this; }
    public UnflaggedOption setRequired(boolean required) { return this; }
    public UnflaggedOption setStringParser(StringParser stringParser) { return this; }
    public UnflaggedOption setDefault(String defaultValue) { return this; }
    public UnflaggedOption setDefault(String[] defaultValues) { return this; }
}
