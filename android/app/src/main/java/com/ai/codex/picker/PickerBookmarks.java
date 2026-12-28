package com.ai.codex.picker;

import android.content.SharedPreferences;
import android.os.Environment;
import org.json.JSONArray;
import java.io.*;
import java.util.*;

final class PickerBookmarks {
    record Place(String name,File dir,String detail,boolean custom,boolean termux){}
    final PickPaths paths;
    private final SharedPreferences prefs;
    private final LinkedHashSet<String> saved=new LinkedHashSet<>();
    PickerBookmarks(PickPaths paths,SharedPreferences prefs){
        this.paths=paths;this.prefs=prefs;
        try{JSONArray a=new JSONArray(prefs.getString("pinned-folders","[]"));for(int i=0;i<Math.min(48,a.length());i++)saved.add(a.getString(i));}
        catch(Exception ignored){}
    }
    private Place shared(String title,String sub){
        File dir=paths.phone==null?null:sub.isEmpty()?paths.phone:new File(paths.phone,sub);
        return new Place(title,dir,(sub.isEmpty()?"/sdcard":"/sdcard/"+sub)+(dir==null?"  ·  需开启存储访问":""),false,false);
    }
    List<Place> entries(){
        List<Place> out=new ArrayList<>();out.add(shared("Codex Projects","codex/Projects"));
        out.add(shared("下载",Environment.DIRECTORY_DOWNLOADS));out.add(shared("SDCard",""));
        out.add(new Place("Termux 根目录",paths.termux,
                paths.termux!=null?"Codex 内置运行环境":"运行环境尚未就绪",false,true));
        out.add(shared("相册",Environment.DIRECTORY_DCIM));out.add(shared("图片",Environment.DIRECTORY_PICTURES));
        out.add(shared("视频",Environment.DIRECTORY_MOVIES));out.add(new Place("本机项目",paths.local,"Codex 私有项目目录",false,false));
        for(String s:saved){File d=new File(s);out.add(new Place(d.getName(),d,s,true,false));}return out;
    }
    boolean isCustom(File f){return saved.contains(f.getPath());}
    boolean isDefault(File f){for(Place p:entries())if(!p.custom() && f.equals(p.dir()))return true;return false;}
    void pin(File f)throws IOException{
        f=paths.directory(f.getPath());if(isDefault(f)||isCustom(f))return;
        if(saved.size()>=48)throw new IOException("书签已满，请先移除不用的书签");
        saved.add(f.getPath());save();
    }
    void remove(File f){saved.remove(f.getPath());save();}
    private void save(){prefs.edit().putString("pinned-folders",new JSONArray(saved).toString()).apply();}
}
