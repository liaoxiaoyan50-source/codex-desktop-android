package com.ai.codex.picker;

import java.io.*;
import java.nio.file.*;
import java.nio.file.attribute.BasicFileAttributes;
import java.util.*;
import java.util.function.*;

/** Flat rows for just the expanded branches; enumeration is performed by the caller off the UI thread. */
final class PickerTree {
    record Entry(File file,boolean folder,long bytes,long modified){}
    record Row(Entry item,int depth,String note){}
    record Listing(List<Entry> entries,PickerOrder order){}
    private final Map<File,Listing> children=new HashMap<>();
    private final Map<File,String> failures=new HashMap<>();
    final LinkedHashSet<File> expanded=new LinkedHashSet<>();
    File root;
    void reset(File at){root=at;children.clear();failures.clear();expanded.clear();expanded.add(at);}
    boolean toggle(File dir){
        if(expanded.remove(dir))return false;
        expanded.add(dir);failures.remove(dir);return true;
    }
    void forget(File dir){children.remove(dir);failures.remove(dir);}
    Listing cached(File dir){return children.get(dir);}
    void loaded(File dir,List<Entry> files,PickerOrder order,String failure){
        if(failure==null){children.put(dir,new Listing(files,order));failures.remove(dir);}else failures.put(dir,failure);
    }
    List<Row> view(PickerFilter filter,Function<File,PickerOrder> orders,Consumer<File> request){
        ArrayList<Row> rows=new ArrayList<>();append(rows,new Entry(root,true,0,0),0,orders,request);
        if(filter.pattern.isEmpty())return rows;
        // Filter the existing tree only. Walk backwards so a child match retains its ancestors.
        boolean[] parent=new boolean[rows.size()+1],keep=new boolean[rows.size()];
        boolean waiting=false,unreadable=false;int hits=0;
        for(int i=rows.size()-1;i>=0;i--){
            Row row=rows.get(i);int depth=row.depth();
            if(row.note()!=null){waiting|=row.note().equals("正在读取…");unreadable|=failures.containsKey(row.item().file());continue;}
            boolean hit=i!=0&&filter.matches(row.item().file().getName());if(hit)hits++;
            keep[i]=i==0||hit||parent[depth];parent[depth]=false;
            if(keep[i]&&depth>0)parent[depth-1]=true;
        }
        ArrayList<Row> filtered=new ArrayList<>();for(int i=0;i<rows.size();i++)if(keep[i])filtered.add(rows.get(i));
        if(hits==0)filtered.add(new Row(rows.get(0).item(),1,waiting?"正在读取…":unreadable?"部分目录无法读取，未找到匹配项":"没有匹配的项目"));
        return filtered;
    }
    private void append(List<Row> out,Entry e,int depth,Function<File,PickerOrder> orders,Consumer<File> request){
        out.add(new Row(e,depth,null));if(!e.folder()||!expanded.contains(e.file()))return;
        Listing listing=children.get(e.file());String err=failures.get(e.file());
        if(err!=null){out.add(new Row(e,depth+1,err));return;}
        if(listing==null){request.accept(e.file());out.add(new Row(e,depth+1,"正在读取…"));return;}
        if(!listing.order().equals(orders.apply(e.file())))request.accept(e.file());
        List<Entry> child=listing.entries();
        if(child.isEmpty())out.add(new Row(e,depth+1,"没有可选的子项"));
        else for(Entry i:child)append(out,i,depth+1,orders,request);
    }
    static List<Entry> read(PickPaths paths,File dir,boolean onlyDirs,File special)throws IOException{
        List<Entry> rows=new ArrayList<>();
        try(DirectoryStream<Path> stream=Files.newDirectoryStream(paths.directory(dir.getPath()).toPath())){
            for(Path p:stream){
                if(Thread.currentThread().isInterrupted())throw new InterruptedIOException();
                File f=p.toFile();if(f.equals(special))continue; // the optional imported root has its own bookmark
                try{BasicFileAttributes a=Files.readAttributes(p,BasicFileAttributes.class,LinkOption.NOFOLLOW_LINKS);
                    if(a.isDirectory() || (!onlyDirs && a.isRegularFile()))rows.add(new Entry(f,a.isDirectory(),a.size(),a.lastModifiedTime().toMillis()));
                }catch(NoSuchFileException | AccessDeniedException gone){}
            }
        }
        return rows;
    }
}
