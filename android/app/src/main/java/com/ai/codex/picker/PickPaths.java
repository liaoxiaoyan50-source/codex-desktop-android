package com.ai.codex.picker;

import java.io.*;
import java.nio.charset.StandardCharsets;
import java.nio.file.*;
import java.util.*;
import org.json.*;

/** The paths offered by the native picker are bound at the same absolute names in Electron. */
public final class PickPaths {
    public static final int LIMIT=64;
    public final File local,phone,termux;
    public PickPaths(File local,File phone) throws IOException {
        this(local,phone,null);
    }
    PickPaths(File local,File phone,File termux) throws IOException {
        this.local=local.getCanonicalFile();this.phone=phone==null?null:phone.getCanonicalFile();
        this.termux=termux==null?null:termux.getCanonicalFile();
    }
    public List<File> roots(){List<File> r=new ArrayList<>();r.add(local);if(phone!=null)r.add(phone);if(termux!=null)r.add(termux);return r;}
    public File rootOf(File f) throws IOException {
        Path p=f.toPath();
        for(File root:roots())if(p.startsWith(root.toPath()))return root;
        throw new IOException("这个位置不在本次可访问的目录中");
    }
    public File checked(String value) throws IOException {
        if(value==null || value.length()>4096 || value.indexOf(0)>=0)throw new IOException("无效的路径");
        File f=new File(value);
        if(!f.isAbsolute() || !f.getCanonicalPath().equals(value))throw new IOException("路径已更改或为符号链接");
        rootOf(f);
        if(!f.canRead() || !(f.isFile() || (f.isDirectory() && f.canExecute())))throw new IOException("文件已移动或当前无法读取："+f.getName());
        return f;
    }
    public File directory(String value) throws IOException {
        File f=checked(value);if(!f.isDirectory())throw new IOException("请选择文件夹");return f;
    }
    File createFolder(File parent,String name) throws IOException {
        if(name==null || name.trim().isEmpty() || name.equals(".") || name.equals("..") || name.contains("/")
                || name.codePoints().anyMatch(Character::isISOControl) || name.getBytes(StandardCharsets.UTF_8).length>255)
            throw new IOException("请输入有效的文件夹名称");
        File f=new File(directory(parent.getPath()),name);
        if(!f.mkdir())throw new IOException("创建失败，请检查是否重名或没有写入权限");
        return directory(f.getPath());
    }
    JSONArray selection(String mode,Collection<String> names) throws Exception {
        boolean project="project".equals(mode);
        if(!project && !"refs".equals(mode))throw new IOException("未知选择类型");
        if(names==null || names.isEmpty() || names.size()>LIMIT || (project && names.size()!=1))throw new IOException("选择数量无效");
        JSONArray out=new JSONArray();
        for(String s:new LinkedHashSet<>(names)) {
            File f=checked(s);
            if(project && (!f.isDirectory() || !f.canWrite()))throw new IOException("项目需要一个可读写的文件夹");
            out.put(new JSONObject().put("path",f.getPath()).put("kind",f.isDirectory()?"folder":"file"));
        }
        return out;
    }
}
