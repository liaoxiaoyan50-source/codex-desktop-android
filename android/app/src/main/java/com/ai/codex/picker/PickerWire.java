package com.ai.codex.picker;

import java.io.*;
import java.nio.charset.StandardCharsets;
import java.nio.file.*;
import org.json.*;

/** One private directory per live Electron window. Requests and replies are published atomically. */
public final class PickerWire {
    private PickerWire() {}
    static boolean validId(String id){return id!=null && id.matches("[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}");}
    static byte[] read(File f,int limit) throws IOException {
        if(!Files.isRegularFile(f.toPath(),LinkOption.NOFOLLOW_LINKS) || f.length()>limit)throw new IOException("请求文件无效");
        try(InputStream in=Files.newInputStream(f.toPath(),LinkOption.NOFOLLOW_LINKS);ByteArrayOutputStream out=new ByteArrayOutputStream()){
            byte[] buf=new byte[2048];for(int n;(n=in.read(buf))!=-1;){if(out.size()+n>limit)throw new IOException("请求过大");out.write(buf,0,n);}
            return out.toByteArray();
        }
    }
    static JSONObject take(File dir) throws Exception {
        File f=new File(dir,"request.json");if(!f.exists())return null;
        try{
            JSONObject q=new JSONObject(new String(read(f,24576),StandardCharsets.UTF_8));
            if(q.getInt("v")!=1 || !validId(q.getString("id")))throw new IOException("请求格式无效");
            return q;
        }finally{Files.deleteIfExists(f.toPath());}
    }
    static void reply(File dir,String id,JSONObject result) throws Exception {
        if(!validId(id))throw new IOException("无效的请求编号");
        byte[] b=result.put("v",1).put("id",id).toString().getBytes(StandardCharsets.UTF_8);
        if(b.length>256*1024)throw new IOException("选择结果太大");
        Path tmp=Files.createTempFile(dir.toPath(),"reply-",".tmp");
        try{
            Files.write(tmp,b);Files.move(tmp,dir.toPath().resolve(id+".json"),StandardCopyOption.ATOMIC_MOVE);
        }finally{Files.deleteIfExists(tmp);}
    }
}
