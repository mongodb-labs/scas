package com.martiansoftware.jsap;

/** Stub for JSAP Switch. */
public class Switch extends Parameter implements Flagged {

    public Switch(String id) { super(id); }
    public Switch(String id, char shortFlag, String longFlag, String help) { super(id); }
    public Switch(String id, char shortFlag, String longFlag) { super(id); }

    @Override public char getShortFlag() { return 0; }
    @Override public Character getShortFlagCharacter() { return null; }
    @Override public String getLongFlag() { return null; }

    public Switch setShortFlag(char shortFlag) { return this; }
    public Switch setLongFlag(String longFlag) { return this; }
    public Switch setDefault(String defaultValue) { return this; }
    public Switch setDefault(String[] defaultValues) { return this; }

    @Override
    public String getSyntax() { return ""; }
}
