package com.ai.codex.picker;

import android.app.Activity;
import android.graphics.*;
import android.media.*;
import android.os.*;
import android.view.*;
import android.widget.*;
import java.io.*;
import java.util.Locale;
import java.util.concurrent.*;

/** A read-only page in the same floating window; no external player or document URI. */
final class PickerMedia extends LinearLayout implements AutoCloseable {
    final File file;
    private final Activity host;private final PickerStyle ui;private final PickPaths paths;
    private final FrameLayout stage;private final TextView message;
    private ImageView image;private SurfaceView screen;private Button play;private SeekBar seek;private TextView time;
    private MediaPlayer player;private Future<?> decode;
    private final Handler main=new Handler(Looper.getMainLooper());
    private boolean closed,ready,wantsPlay,userSeeking,foreground=true;private int savedMs;
    PickerMedia(Activity host,PickerStyle ui,PickPaths paths,File file,boolean video,ExecutorService worker,Runnable back,int position,PickerWindow window){
        super(host);this.host=host;this.ui=ui;this.paths=paths;this.file=file;savedMs=position;wantsPlay=position==0;
        setOrientation(VERTICAL);setBackgroundColor(ui.surface);
        LinearLayout head=ui.row();ui.pad(head,4,2,14,2);addView(head);
        head.addView(ui.action("返回",false,v->back.run()));TextView title=ui.text(file.getName(),16,ui.ink,true);ui.oneLine(title);head.addView(title,ui.flex());
        head.addView(window.toggleButton());
        stage=new FrameLayout(host);stage.setBackgroundColor(0xff111512);addView(stage,new LayoutParams(-1,0,1));
        message=ui.text("正在打开…",14,0xffedf4ee,false);message.setGravity(Gravity.CENTER);ui.pad(message,12,0,12,0);
        if(video)video();else{
            image=new ImageView(host);image.setContentDescription("图片预览");image.setScaleType(ImageView.ScaleType.FIT_CENTER);stage.addView(image,-1,-1);
            decode=worker.submit(()->{try{
                Bitmap bitmap=readImage(paths.checked(file.getPath()),Math.min(1920,Math.max(720,host.getResources().getDisplayMetrics().heightPixels)));
                host.runOnUiThread(()->{if(closed){bitmap.recycle();return;}image.setImageBitmap(bitmap);message.setVisibility(GONE);});
            }catch(Exception bad){host.runOnUiThread(()->failed("图片无法解码"));}});
        }
        stage.addView(message,new FrameLayout.LayoutParams(-1,-1,Gravity.CENTER));
    }
    static Bitmap readImage(File file,int limit)throws IOException{
        return ImageDecoder.decodeBitmap(ImageDecoder.createSource(file),(decoder,info,source)->{
            int w=info.getSize().getWidth(),h=info.getSize().getHeight();double factor=Math.min(1d,(double)limit/Math.max(w,h));
            decoder.setTargetSize(Math.max(1,(int)(w*factor)),Math.max(1,(int)(h*factor)));
            decoder.setAllocator(ImageDecoder.ALLOCATOR_SOFTWARE);
        });
    }
    private void video(){
        LinearLayout controls=ui.row();ui.pad(controls,6,0,8,0);addView(controls,-1,ui.dp(50));
        play=ui.action("播放",false,v->{if(!ready)return;try{
            if(player.isPlaying()){wantsPlay=false;player.pause();}
            else{wantsPlay=true;if(position()>=player.getDuration()-150)player.seekTo(0);player.start();}update();
        }catch(IllegalStateException e){failed("视频播放失败");}});
        controls.addView(play);seek=new SeekBar(host);seek.setContentDescription("视频进度");controls.addView(seek,ui.flex());
        time=ui.text("0:00",12,ui.muted,false);controls.addView(time);play.setEnabled(false);seek.setEnabled(false);
        seek.setOnSeekBarChangeListener(new SeekBar.OnSeekBarChangeListener(){
            public void onStartTrackingTouch(SeekBar b){userSeeking=true;}
            public void onStopTrackingTouch(SeekBar b){userSeeking=false;if(ready)player.seekTo(b.getProgress());}
            public void onProgressChanged(SeekBar b,int pos,boolean user){if(user)time.setText(clock(pos));}
        });
        screen=new SurfaceView(host);screen.setContentDescription("视频预览");stage.addView(screen,new FrameLayout.LayoutParams(-1,-1,Gravity.CENTER));
        screen.getHolder().addCallback(new SurfaceHolder.Callback(){
            public void surfaceCreated(SurfaceHolder holder){if(foreground)open(holder);}
            public void surfaceChanged(SurfaceHolder h,int fmt,int w,int height){}
            public void surfaceDestroyed(SurfaceHolder holder){releasePlayer();}
        });
        stage.addOnLayoutChangeListener((v,l,t,r,b,ol,ot,orr,ob)->{if(ready)fit();});
    }
    private void open(SurfaceHolder holder){
        if(closed||player!=null)return;
        try(FileInputStream in=new FileInputStream(paths.checked(file.getPath()))){
            MediaPlayer p=new MediaPlayer();player=p;p.setAudioAttributes(new AudioAttributes.Builder().setUsage(AudioAttributes.USAGE_MEDIA)
                    .setContentType(AudioAttributes.CONTENT_TYPE_MOVIE).build());
            p.setDisplay(holder);p.setDataSource(in.getFD());
            p.setOnPreparedListener(mp->{if(mp!=player||closed)return;ready=true;message.setVisibility(GONE);
                play.setEnabled(true);seek.setEnabled(true);seek.setMax(Math.max(1,p.getDuration()));fit();
                if(savedMs>0)p.seekTo(savedMs);if(wantsPlay&&foreground)p.start();update();});
            p.setOnVideoSizeChangedListener((mp,w,h)->{if(mp==player&&ready)fit();});
            p.setOnCompletionListener(mp->{if(mp==player){wantsPlay=false;update();}});
            p.setOnErrorListener((mp,a,b)->{if(mp==player)failed("此视频无法在本机播放");return true;});
            p.prepareAsync();
        }catch(Exception e){failed("此视频无法在本机播放");}
    }
    private void fit(){
        int sw=stage.getWidth(),sh=stage.getHeight(),w=player.getVideoWidth(),h=player.getVideoHeight();
        if(sw<=0||sh<=0||w<=0||h<=0)return;double scale=Math.min((double)sw/w,(double)sh/h);
        int x=Math.max(1,(int)(w*scale)),y=Math.max(1,(int)(h*scale));
        if(screen.getLayoutParams().width!=x||screen.getLayoutParams().height!=y)screen.setLayoutParams(new FrameLayout.LayoutParams(x,y,Gravity.CENTER));
    }
    private static String clock(int ms){return String.format(Locale.ROOT,"%d:%02d",ms/60000,(ms/1000)%60);}
    int position(){try{return ready?Math.max(0,player.getCurrentPosition()):savedMs;}catch(IllegalStateException e){return savedMs;}}
    private final Runnable pulse=this::update;
    private void update(){
        main.removeCallbacks(pulse);if(!ready||closed)return;
        boolean playing=player.isPlaying();play.setText(playing?"暂停":"播放");
        if(!userSeeking){seek.setProgress(position());time.setText(clock(position())+" / "+clock(seek.getMax()));}
        if(playing)main.postDelayed(pulse,350);
    }
    private void failed(String text){
        if(closed)return;releasePlayer();message.setVisibility(VISIBLE);message.setText(text+"，仍可返回勾选文件。");
    }
    private void releasePlayer(){
        main.removeCallbacks(pulse);savedMs=position();ready=false;
        if(player!=null){MediaPlayer p=player;player=null;p.setOnPreparedListener(null);p.setOnErrorListener(null);p.setOnCompletionListener(null);
            p.setOnVideoSizeChangedListener(null);p.release();}
        if(play!=null){play.setEnabled(false);seek.setEnabled(false);}
    }
    void background(){foreground=false;wantsPlay=false;releasePlayer();}
    void foreground(){foreground=true;if(screen!=null && screen.getHolder().getSurface().isValid())open(screen.getHolder());}
    public void close(){closed=true;releasePlayer();if(decode!=null)decode.cancel(true);if(image!=null)image.setImageDrawable(null);}
}
