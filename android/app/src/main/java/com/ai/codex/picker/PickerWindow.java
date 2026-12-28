package com.ai.codex.picker;

import android.app.Activity;
import android.graphics.Insets;
import android.graphics.Rect;
import android.view.*;
import android.widget.ImageButton;
import java.util.*;

/** Sizes an actual application dialog window relative to the task, including in split screen. */
final class PickerWindow {
    private final Activity activity;
    private final PickerStyle ui;
    private final Window window;private final View panel;
    private final Set<ImageButton> toggles=Collections.newSetFromMap(new WeakHashMap<>());
    private boolean fullscreen;
    private int limitX,limitY,offsetX,offsetY;

    PickerWindow(Activity activity,PickerStyle ui,View panel,View handle){
        this.activity=activity;this.ui=ui;this.panel=panel;window=activity.getWindow();
        window.setGravity(Gravity.CENTER);
        window.setSoftInputMode(WindowManager.LayoutParams.SOFT_INPUT_ADJUST_RESIZE
                |WindowManager.LayoutParams.SOFT_INPUT_STATE_ALWAYS_HIDDEN);
        panel.setOnApplyWindowInsetsListener((v,in)->{resize();return v.onApplyWindowInsets(in);});
        panel.getViewTreeObserver().addOnGlobalLayoutListener(this::resize);
        handle.setOnTouchListener(new View.OnTouchListener(){
            float startX,startY;int initialX,initialY;boolean moving;
            final int slop=ViewConfiguration.get(activity).getScaledTouchSlop();
            public boolean onTouch(View v,MotionEvent e){
                if(fullscreen)return false;
                switch(e.getActionMasked()){
                    case MotionEvent.ACTION_DOWN:
                        startX=e.getRawX();startY=e.getRawY();initialX=offsetX;initialY=offsetY;moving=false;return true;
                    case MotionEvent.ACTION_MOVE:
                        float dx=e.getRawX()-startX,dy=e.getRawY()-startY;
                        if(!moving && Math.hypot(dx,dy)<slop)return true;
                        moving=true;offsetX=clamp(initialX+Math.round(dx),limitX);offsetY=clamp(initialY+Math.round(dy),limitY);
                        WindowManager.LayoutParams a=window.getAttributes();apply(a.width,a.height);return true;
                    case MotionEvent.ACTION_UP: if(!moving)v.performClick();return true;
                    case MotionEvent.ACTION_CANCEL:return true;
                    default:return false;
                }
            }
        });
        setMode(PickerStorage.prefs(activity).getBoolean("fullscreen",false));
    }
    ImageButton toggleButton(){
        ImageButton b=ui.iconButton(PickerStyle.Icon.EXPAND,"切换全屏",v->{
            setMode(!fullscreen);PickerStorage.prefs(activity).edit().putBoolean("fullscreen",fullscreen).apply();
        });toggles.add(b);label(b);return b;
    }
    private void label(ImageButton b){
        b.setImageDrawable(ui.glyph(fullscreen?PickerStyle.Icon.RESTORE:PickerStyle.Icon.EXPAND,ui.ink,21));
        String name=fullscreen?"恢复浮窗":"切换全屏";b.setContentDescription(name);b.setTooltipText(name);
    }
    private void setMode(boolean full){
        fullscreen=full;int radius=full?0:20;
        panel.setBackground(ui.shape(ui.surface,radius));panel.setClipToOutline(!full);
        window.setBackgroundDrawable(ui.shape(ui.surface,radius));window.setElevation(full?0:ui.dp(16));
        activity.setFinishOnTouchOutside(!full);
        if(full)window.clearFlags(WindowManager.LayoutParams.FLAG_DIM_BEHIND);else window.addFlags(WindowManager.LayoutParams.FLAG_DIM_BEHIND);
        window.setDimAmount(full?0f:.40f);for(ImageButton b:toggles)label(b);resize();
    }
    private static int clamp(int value,int limit){return Math.min(limit,Math.max(-limit,value));}
    private void resize(){
        if(fullscreen){apply(WindowManager.LayoutParams.MATCH_PARENT,WindowManager.LayoutParams.MATCH_PARENT);return;}
        WindowMetrics metrics=activity.getWindowManager().getCurrentWindowMetrics();Rect b=metrics.getBounds();
        WindowInsets in=metrics.getWindowInsets();
        Insets safe=in.getInsetsIgnoringVisibility(WindowInsets.Type.systemBars()|WindowInsets.Type.displayCutout());
        Insets ime=in.getInsets(WindowInsets.Type.ime());
        int w=b.width()-Math.max(ime.left,safe.left)-Math.max(ime.right,safe.right);
        int h=b.height()-Math.max(ime.top,safe.top)-Math.max(ime.bottom,safe.bottom);
        if(w<=0 || h<=0)return;
        int roomX=Math.min(ui.dp(16),w/18),roomY=Math.min(ui.dp(12),h/24);
        int width=Math.max(1,Math.min(ui.dp(624),w-2*roomX));
        int height=Math.max(1,Math.min(Math.min(ui.dp(668),h-2*roomY),
                Math.round(h*(h<ui.dp(490)?.91f:.79f))));
        limitX=Math.max(0,(w-width)/2-ui.dp(6));limitY=Math.max(0,(h-height)/2-ui.dp(6));
        offsetX=clamp(offsetX,limitX);offsetY=clamp(offsetY,limitY);apply(width,height);
    }
    private void apply(int width,int height){
        WindowManager.LayoutParams a=window.getAttributes();
        int x=fullscreen?0:offsetX,y=fullscreen?0:offsetY;
        if(a.width==width && a.height==height && a.x==x && a.y==y)return;
        a.width=width;a.height=height;a.x=x;a.y=y;window.setAttributes(a);
    }
}
