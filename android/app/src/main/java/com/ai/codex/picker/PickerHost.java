package com.ai.codex.picker;

import android.app.Activity;
import android.content.Intent;
import android.os.FileObserver;
import android.os.Handler;
import android.os.Looper;
import android.util.Log;
import java.io.File;
import java.io.IOException;
import java.nio.file.Files;
import java.nio.file.LinkOption;

/** Only the visible desktop Activity can present a chooser for its running desktop session. */
public final class PickerHost implements AutoCloseable, PickerExchange.Host {
    public static final int REQUEST = 0x5231;
    public final String token;
    private final Activity activity;
    private final PickerExchange exchange;
    private final boolean shared;
    private final Handler main = new Handler(Looper.getMainLooper());
    private final FileObserver observer;
    private boolean active, closed;
    public PickerHost(Activity activity, String token) throws IOException {
        if (!PickerWire.validId(token)) throw new IOException("无效的桌面会话");
        this.activity=activity; this.token=token;
        File dir=new File(activity.getCacheDir(),"x11/picker-"+token);
        if(!Files.isDirectory(dir.toPath(),LinkOption.NOFOLLOW_LINKS))throw new IOException("桌面选择通道未就绪");
        shared=PickerStorage.phoneRoot(activity)!=null;
        exchange=new PickerExchange(dir,PickerStorage.paths(activity,shared),this);
        observer=new FileObserver(dir,FileObserver.MOVED_TO|FileObserver.CLOSE_WRITE){
            @Override public void onEvent(int event,String name){if("request.json".equals(name))main.post(PickerHost.this::drain);}
        };
        observer.startWatching();
    }
    // Some ROMs miss inotify notifications from PRoot. Check only while the desktop is visible.
    private final Runnable sweep=new Runnable(){public void run(){
        if(!closed && active){drain();main.postDelayed(this,1500);}
    }};
    public void active(boolean value){active=value;main.removeCallbacks(sweep);if(value&&!closed)main.post(sweep);}
    private void drain(){
        if(!active||closed||activity.isFinishing())return;
        try{exchange.drain();}catch(Exception e){Log.w("CodexPicker","读取请求失败",e);}
    }
    public String recent(){return PickerStorage.prefs(activity).getString("lastProject","");}
    public void remember(String path){PickerStorage.prefs(activity).edit().putString("lastProject",path).apply();}
    public void show(String id,String op,File start){
        activity.startActivityForResult(new Intent(activity,NativePickerActivity.class).putExtra("id",id)
            .putExtra("mode",op).putExtra("start",start.getPath()).putExtra("shared",shared),REQUEST);
    }
    public void result(int code,Intent data){
        try{
            if(data==null)exchange.cancel();
            else exchange.finish(data.getStringExtra("id"),code==Activity.RESULT_OK?data.getStringArrayListExtra("paths"):null);
        }catch(Exception e){Log.w("CodexPicker","返回选择失败",e);}
    }
    public void close(){
        closed=true;observer.stopWatching();main.removeCallbacksAndMessages(null);
        try{exchange.cancel();}catch(Exception e){Log.d("CodexPicker","会话已结束",e);}
    }
}
