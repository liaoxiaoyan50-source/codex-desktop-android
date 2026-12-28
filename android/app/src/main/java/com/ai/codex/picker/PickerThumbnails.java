package com.ai.codex.picker;

import android.graphics.Bitmap;
import android.graphics.drawable.Drawable;
import android.media.ThumbnailUtils;
import android.os.*;
import android.util.LruCache;
import android.util.Size;
import android.widget.ImageView;
import java.io.*;
import java.util.*;
import java.util.concurrent.*;

/** Only attached rows acquire work. A rebound row can never accept an older row's result. */
final class PickerThumbnails implements AutoCloseable {
    record Key(File file,long bytes,long modified,boolean video){}
    interface Decode { Bitmap read(Key key,int edge,CancellationSignal cancel)throws IOException; }
    private final PickerStyle ui;private final Decode decode;private final int edge;
    private final Handler main=new Handler(Looper.getMainLooper());
    private final ThreadPoolExecutor workers=new ThreadPoolExecutor(2,2,0,TimeUnit.SECONDS,new LinkedBlockingQueue<>(),
        task->new Thread(()->{android.os.Process.setThreadPriority(android.os.Process.THREAD_PRIORITY_BACKGROUND);task.run();},"picker-thumbnail"));
    private final Map<Key,Job> jobs=new HashMap<>();
    private final LruCache<Key,Boolean> failures=new LruCache<>(96);
    private final LruCache<Key,Bitmap> cache=new LruCache<>((int)Math.min(8L<<20,Runtime.getRuntime().maxMemory()/32)){
        @Override protected int sizeOf(Key k,Bitmap b){return Math.max(1,b.getAllocationByteCount());}
    };
    private boolean closed;
    PickerThumbnails(PickerStyle ui,PickPaths paths){this(ui,(key,edge,cancel)->{
        File f=paths.checked(key.file().getPath());cancel.throwIfCanceled();
        Bitmap b=key.video()?ThumbnailUtils.createVideoThumbnail(f,new Size(edge,edge),cancel):PickerMedia.readImage(f,edge);
        cancel.throwIfCanceled();return b;
    });}
    PickerThumbnails(PickerStyle ui,Decode decode){this.ui=ui;this.decode=decode;edge=Math.min(224,Math.max(64,ui.dp(48)));}
    final class Slot extends ImageView {
        private Key key;private Job job;
        Slot(){super(ui.ctx);}
        void bind(Key next,Drawable fallback,boolean folder){
            if(next!=null&&next.equals(key))return;
            drop();key=next;int pad=folder?ui.dp(3):0;setPadding(pad,pad,pad,pad);
            setScaleType(folder?ScaleType.FIT_CENTER:ScaleType.CENTER);setImageDrawable(fallback);
            setBackground(next==null?null:ui.shape(ui.band,6));setClipToOutline(next!=null);
            if(next!=null&&isAttachedToWindow())request();
        }
        private void request(){
            if(closed||key==null||job!=null)return;
            Bitmap b=cache.get(key);
            if(b!=null){show(b);return;}if(failures.get(key)!=null)return;
            job=jobs.get(key);if(job==null){job=new Job(key);jobs.put(key,job);job.slots.add(this);workers.execute(job);}else job.slots.add(this);
        }
        private void show(Bitmap bitmap){setScaleType(ScaleType.CENTER_CROP);setImageBitmap(bitmap);}
        private void drop(){
            Job j=job;job=null;if(j!=null && j.slots.remove(this)&&j.slots.isEmpty()){
                jobs.remove(j.key);workers.remove(j);j.cancel.cancel();
            }
        }
        @Override protected void onAttachedToWindow(){super.onAttachedToWindow();request();}
        @Override protected void onDetachedFromWindow(){drop();super.onDetachedFromWindow();}
    }
    private final class Job implements Runnable {
        final Key key;final Set<Slot> slots=new HashSet<>();final CancellationSignal cancel=new CancellationSignal();
        Job(Key key){this.key=key;}
        public void run(){
            Bitmap result=null;
            try{cancel.throwIfCanceled();result=decode.read(key,edge,cancel);}catch(IOException|RuntimeException ignored){}
            final Bitmap b=result;
            main.post(()->{if(closed||jobs.get(key)!=this||cancel.isCanceled())return;jobs.remove(key);
                if(b==null)failures.put(key,true);else cache.put(key,b);
                for(Slot s:slots){s.job=null;if(b!=null&&key.equals(s.key))s.show(b);}slots.clear();});
        }
    }
    public void close(){
        closed=true;for(Job j:jobs.values()){j.cancel.cancel();for(Slot s:j.slots)s.job=null;j.slots.clear();}
        jobs.clear();workers.shutdownNow();main.removeCallbacksAndMessages(null);cache.evictAll();failures.evictAll();
    }
}
