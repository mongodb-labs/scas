package com.martiansoftware.jsap.stringparsers;

import com.martiansoftware.jsap.ParseException;
import com.martiansoftware.jsap.StringParser;

/** Stub for JSAP EnumeratedStringParser. */
public class EnumeratedStringParser extends StringParser {
    public static final char CONSTRUCTOR_VALUE_SEPARATOR = ';';
    public static EnumeratedStringParser getParser(String validOptionValues) { return new EnumeratedStringParser(validOptionValues); }
    public static EnumeratedStringParser getParser(String validOptionValues, boolean caseSensitive) { return new EnumeratedStringParser(validOptionValues, caseSensitive); }
    public static EnumeratedStringParser getParser(String validOptionValues, boolean caseSensitive, boolean checkOptionChars) { return new EnumeratedStringParser(validOptionValues, caseSensitive, checkOptionChars); }
    public EnumeratedStringParser(String validOptionValues) {}
    public EnumeratedStringParser(String validOptionValues, boolean caseSensitive) {}
    public EnumeratedStringParser(String validOptionValues, boolean caseSensitive, boolean checkOptionChars) {}
    @Override public Object parse(String arg) throws ParseException { return null; }
}
