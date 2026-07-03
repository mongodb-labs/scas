package com.martiansoftware.jsap;

/**
 * Stub for JSAP Parameter.
 */
public abstract class Parameter {

    protected Parameter() {}
    protected Parameter(String id) {}

    public String getID() { return null; }
    public final String getUsageName() { return null; }
    public final String[] getDefault() { return null; }
    public final String getHelp() { return ""; }
    public final Parameter setHelp(String help) { return this; }

    public abstract String getSyntax();
    public final String getUsage() { return ""; }
}
