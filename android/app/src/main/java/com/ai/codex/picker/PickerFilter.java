package com.ai.codex.picker;
import java.util.Locale;

/** Plain text matches a substring; * and ? optionally match a whole file name. */
final class PickerFilter {
    final String pattern;private final boolean glob;
    PickerFilter(String input){pattern=input.trim().toLowerCase(Locale.ROOT);glob=pattern.indexOf('*')>=0||pattern.indexOf('?')>=0;}
    boolean matches(String name){
        String s=name.toLowerCase(Locale.ROOT);if(!glob)return s.contains(pattern);
        int i=0,j=0,star=-1,retry=0;
        while(i<s.length()){
            if(j<pattern.length()&&pattern.charAt(j)=='*'){star=j++;retry=i;}
            else if(j<pattern.length()&&(pattern.charAt(j)=='?'||pattern.charAt(j)==s.charAt(i))){i++;j++;}
            else if(star>=0){j=star+1;i=++retry;}else return false;
        }
        while(j<pattern.length()&&pattern.charAt(j)=='*')j++;return j==pattern.length();
    }
}
