package com.ai.codex.picker;

import java.io.*;
import java.util.*;
import org.json.*;

/** Shared request handler; the Android host supplies only presentation and recent-directory storage. */
public final class PickerExchange {
    public interface Host {
        String recent(); void remember(String project); void show(String id,String mode,File start) throws Exception;
    }
    private final File wire;private final PickPaths paths;private final Host host;
    private String pending,mode;
    public PickerExchange(File wire,PickPaths paths,Host host){this.wire=wire;this.paths=paths;this.host=host;}
    public void drain() throws Exception {
        if(pending!=null)return;
        JSONObject q=PickerWire.take(wire);if(q==null)return;
        String id=q.getString("id"),op=q.optString("op");
        try {
            if(!op.equals("project") && !op.equals("refs"))throw new IOException("不支持的选择操作");
            File start=null;
            for(String value:Arrays.asList(q.optString("start"),host.recent())){
                try{start=paths.directory(value);break;}catch(IOException ignored){}
            }
            if(start==null && paths.phone!=null)try{start=paths.directory(new File(paths.phone,"codex/Projects").getPath());}catch(IOException ignored){}
            pending=id;mode=op;host.show(id,op,start==null?paths.local:start);
        }catch(Exception e){pending=null;PickerWire.reply(wire,id,new JSONObject().put("error",message(e)));}
    }
    public void finish(String id,List<String> picked) throws Exception {
        if(pending==null || !pending.equals(id))return;
        String op=mode;pending=null;
        JSONObject reply=new JSONObject();
        try {
            JSONArray items=picked==null?new JSONArray():paths.selection(op,picked);
            reply.put("canceled",picked==null).put("items",items);
            if(picked!=null && op.equals("project"))host.remember(items.getJSONObject(0).getString("path"));
        }catch(Exception e){reply=new JSONObject().put("error",message(e));}
        PickerWire.reply(wire,id,reply);
    }
    public void cancel() throws Exception {if(pending!=null)finish(pending,null);}
    public String pending(){return pending;}
    private static String message(Exception e){return e.getMessage()==null?"文件选择未完成":e.getMessage();}
}
