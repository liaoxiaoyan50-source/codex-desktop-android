package com.ai.codex.picker;

import android.content.SharedPreferences;
import java.io.File;
import java.text.Collator;
import java.util.*;

record PickerOrder(Key key,boolean reverse){
    enum Key {
        NAME("按名称"), SIZE("按大小"), DATE("按日期"), TYPE("按类型");
        final String label;Key(String label){this.label=label;}
    }
    static final PickerOrder DEFAULT=new PickerOrder(Key.NAME,false);
    Comparator<PickerTree.Entry> comparator(){
        Collator names=Collator.getInstance();
        return (a,b)->{
            if(a.folder()!=b.folder())return a.folder()?-1:1;
            String an=a.file().getName(),bn=b.file().getName();
            int n=switch(key){
                case SIZE -> a.folder()?0:Long.compare(a.bytes(),b.bytes());
                case DATE -> Long.compare(a.modified(),b.modified());
                case TYPE -> a.folder()?0:extension(an).compareTo(extension(bn));
                default -> 0;
            };
            if(n==0)n=names.compare(an,bn);if(n==0)n=an.compareTo(bn);
            return reverse?-Integer.signum(n):Integer.signum(n);
        };
    }
    private static String extension(String s){
        int dot=s.lastIndexOf('.');return dot<=0?"":s.substring(dot+1).toLowerCase(Locale.ROOT);
    }
    private String encode(){return key.name()+(reverse?"-":"+");}
    private static PickerOrder decode(String s){
        if(s!=null)for(Key k:Key.values()){
            if(s.equals(k.name()+"+"))return new PickerOrder(k,false);
            if(s.equals(k.name()+"-"))return new PickerOrder(k,true);
        }return DEFAULT;
    }
    static final class Store {
        private final SharedPreferences prefs;
        private final Map<String,PickerOrder> local=new TreeMap<>();private PickerOrder global;
        Store(SharedPreferences p){
            prefs=p;global=decode(p.getString("default",null));
            p.getAll().forEach((k,v)->{if(k.startsWith("/")&&v instanceof String)local.put(k,decode((String)v));});
        }
        PickerOrder forDir(File d){return local.getOrDefault(d.getPath(),global);}
        boolean isLocal(File d){return local.containsKey(d.getPath());}
        List<String> folders(){return new ArrayList<>(local.keySet());}
        void save(File d,PickerOrder order,boolean onlyHere){
            SharedPreferences.Editor e=prefs.edit();String key=d.getPath();
            if(onlyHere){local.put(key,order);e.putString(key,order.encode());}
            else{local.remove(key);global=order;e.remove(key).putString("default",order.encode());}e.apply();
        }
        void clear(Collection<String> keys){
            SharedPreferences.Editor e=prefs.edit();for(String k:keys)if(local.remove(k)!=null)e.remove(k);e.apply();
        }
    }
}
