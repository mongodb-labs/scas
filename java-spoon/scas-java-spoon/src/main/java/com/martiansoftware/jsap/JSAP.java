package com.martiansoftware.jsap;

import java.net.URL;

/** Stub for JSAP. */
public class JSAP {

    public static final char NO_SHORTFLAG = '\0';
    public static final String NO_LONGFLAG = null;
    public static final char DEFAULT_LISTSEPARATOR = java.io.File.pathSeparatorChar;
    public static final String DEFAULT_PARAM_HELP_SEPARATOR = "\n";
    public static final boolean REQUIRED = true;
    public static final boolean NOT_REQUIRED = false;
    public static final boolean LIST = true;
    public static final boolean NOT_LIST = false;
    public static final boolean MULTIPLEDECLARATIONS = true;
    public static final boolean NO_MULTIPLEDECLARATIONS = false;
    public static final boolean GREEDY = true;
    public static final boolean NOT_GREEDY = false;
    public static final String NO_DEFAULT = null;
    public static final String NO_HELP = null;
    public static final int DEFAULT_SCREENWIDTH = 80;

    public static final com.martiansoftware.jsap.stringparsers.BigDecimalStringParser BIGDECIMAL_PARSER = com.martiansoftware.jsap.stringparsers.BigDecimalStringParser.getParser();
    public static final com.martiansoftware.jsap.stringparsers.BigIntegerStringParser BIGINTEGER_PARSER = com.martiansoftware.jsap.stringparsers.BigIntegerStringParser.getParser();
    public static final com.martiansoftware.jsap.stringparsers.BooleanStringParser BOOLEAN_PARSER = com.martiansoftware.jsap.stringparsers.BooleanStringParser.getParser();
    public static final com.martiansoftware.jsap.stringparsers.ByteStringParser BYTE_PARSER = com.martiansoftware.jsap.stringparsers.ByteStringParser.getParser();
    public static final com.martiansoftware.jsap.stringparsers.CharacterStringParser CHARACTER_PARSER = com.martiansoftware.jsap.stringparsers.CharacterStringParser.getParser();
    public static final com.martiansoftware.jsap.stringparsers.ClassStringParser CLASS_PARSER = com.martiansoftware.jsap.stringparsers.ClassStringParser.getParser();
    public static final com.martiansoftware.jsap.stringparsers.ColorStringParser COLOR_PARSER = com.martiansoftware.jsap.stringparsers.ColorStringParser.getParser();
    public static final com.martiansoftware.jsap.stringparsers.DoubleStringParser DOUBLE_PARSER = com.martiansoftware.jsap.stringparsers.DoubleStringParser.getParser();
    public static final com.martiansoftware.jsap.stringparsers.FloatStringParser FLOAT_PARSER = com.martiansoftware.jsap.stringparsers.FloatStringParser.getParser();
    public static final com.martiansoftware.jsap.stringparsers.InetAddressStringParser INETADDRESS_PARSER = com.martiansoftware.jsap.stringparsers.InetAddressStringParser.getParser();
    public static final com.martiansoftware.jsap.stringparsers.IntegerStringParser INTEGER_PARSER = com.martiansoftware.jsap.stringparsers.IntegerStringParser.getParser();
    public static final com.martiansoftware.jsap.stringparsers.IntSizeStringParser INTSIZE_PARSER = com.martiansoftware.jsap.stringparsers.IntSizeStringParser.getParser();
    public static final com.martiansoftware.jsap.stringparsers.LongSizeStringParser LONGSIZE_PARSER = com.martiansoftware.jsap.stringparsers.LongSizeStringParser.getParser();
    public static final com.martiansoftware.jsap.stringparsers.LongStringParser LONG_PARSER = com.martiansoftware.jsap.stringparsers.LongStringParser.getParser();
    public static final com.martiansoftware.jsap.stringparsers.PackageStringParser PACKAGE_PARSER = com.martiansoftware.jsap.stringparsers.PackageStringParser.getParser();
    public static final com.martiansoftware.jsap.stringparsers.ShortStringParser SHORT_PARSER = com.martiansoftware.jsap.stringparsers.ShortStringParser.getParser();
    public static final com.martiansoftware.jsap.stringparsers.StringStringParser STRING_PARSER = com.martiansoftware.jsap.stringparsers.StringStringParser.getParser();
    public static final com.martiansoftware.jsap.stringparsers.URLStringParser URL_PARSER = com.martiansoftware.jsap.stringparsers.URLStringParser.getParser();

    public JSAP() {}
    public JSAP(URL jsapXML) throws java.io.IOException, JSAPException {}
    public JSAP(String resourceName) throws java.io.IOException, JSAPException {}

    public void setUsage(String usage) {}
    public void setHelp(String help) {}
    public String getHelp() { return ""; }
    public String getHelp(int screenWidth) { return ""; }
    public String getHelp(int screenWidth, String paramSeparator) { return ""; }
    public String getSyntax() { return ""; }
    public void registerParameter(Parameter param) {}
    public JSAPResult parse(String[] args) throws JSAPException { return new JSAPResult(this); }
    public boolean contains(String id) { return false; }
}
