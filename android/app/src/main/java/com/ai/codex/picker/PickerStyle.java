package com.ai.codex.picker;

import com.ai.codex.R;

import android.content.Context;
import android.content.res.ColorStateList;
import android.content.res.Configuration;
import android.graphics.*;
import android.graphics.drawable.*;
import android.text.TextUtils;
import android.view.*;
import android.widget.*;
import androidx.core.graphics.PathParser;
import java.util.Locale;

/** Colors and small vector drawings shared by the picker chrome and recycled file rows. */
final class PickerStyle {
    final Context ctx;
    final boolean night;
    final int surface,band,line,ink,muted,accent,onAccent,soft,folder,folderBg,blue,blueBg,violet,violetBg;
    PickerStyle(Context ctx){
        this.ctx=ctx;night=(ctx.getResources().getConfiguration().uiMode & Configuration.UI_MODE_NIGHT_MASK)==Configuration.UI_MODE_NIGHT_YES;
        surface=c(0xfffdfefd,0xff1c2422);band=c(0xfff1f5f2,0xff252f2b);line=c(0xffdce5df,0xff36423c);
        ink=c(0xff172b22,0xffedf4ee);muted=c(0xff53685d,0xffb0c2b6);
        accent=c(0xff17634f,0xff8ed5b8);onAccent=c(0xffffffff,0xff0b3528);soft=c(0xffdcefe5,0xff264637);
        folder=c(0xff996527,0xffe8be85);folderBg=c(0xffffefd9,0xff43362a);
        blue=c(0xff346793,0xffa4cdfa);blueBg=c(0xffe8f0fa,0xff2c3948);
        violet=c(0xff714a96,0xffd0b1ec);violetBg=c(0xfff0eafa,0xff3d3049);
    }
    private int c(int light,int dark){return night?dark:light;}
    int dp(float n){return Math.round(ctx.getResources().getDisplayMetrics().density*n);}
    GradientDrawable shape(int color,int radius){
        GradientDrawable d=new GradientDrawable();d.setColor(color);d.setCornerRadius(dp(radius));return d;
    }
    Drawable press(int color,int radius){
        return new RippleDrawable(ColorStateList.valueOf(night?0x33c2e5d2:0x20265743),shape(color,radius),shape(-1,radius));
    }
    LinearLayout column(){LinearLayout l=new LinearLayout(ctx);l.setOrientation(LinearLayout.VERTICAL);return l;}
    LinearLayout row(){LinearLayout l=new LinearLayout(ctx);l.setGravity(Gravity.CENTER_VERTICAL);return l;}
    LinearLayout.LayoutParams flex(){return new LinearLayout.LayoutParams(0,-2,1);}
    void pad(View v,int l,int t,int r,int b){v.setPaddingRelative(dp(l),dp(t),dp(r),dp(b));}
    TextView text(String title,int size,int color,boolean medium){
        TextView t=new TextView(ctx);t.setText(title);t.setTextSize(size);t.setTextColor(color);
        if(medium)t.setTypeface(Typeface.create("sans-serif-medium",Typeface.NORMAL));return t;
    }
    void oneLine(TextView t){t.setSingleLine(true);t.setEllipsize(TextUtils.TruncateAt.END);}
    Button action(String title,boolean primary,View.OnClickListener click){
        Button b=new Button(ctx,null,android.R.attr.borderlessButtonStyle);
        b.setAllCaps(false);b.setText(title);b.setTextSize(15);b.setTextColor(primary?onAccent:accent);
        b.setTypeface(Typeface.create("sans-serif-medium",0));b.setMinWidth(0);b.setMinimumWidth(0);
        b.setMinHeight(dp(48));b.setMinimumHeight(dp(48));pad(b,primary?16:10,0,primary?16:10,0);
        b.setBackground(press(primary?accent:Color.TRANSPARENT,14));b.setOnClickListener(click);return b;
    }
    enum Icon {
        FOLDER("M3 8V6a1.5 1.5 0 0 1 1.5-1.5H9l2.3 2.4h8.2A1.5 1.5 0 0 1 21 8.4V18a1.5 1.5 0 0 1-1.5 1.5h-15A1.5 1.5 0 0 1 3 18V8Zm0 1.6h18"),
        DOC("M6 3.5h8l4 4v13H6z M14 3.8V8h4 M9 12h6 M9 15.5h5"),
        CODE("M8 8l-4 4 4 4 M16 8l4 4-4 4 M13.5 6l-3 12"),
        IMAGE("M3.5 5h17v14h-17z M4 16l5-5 3.5 3.5 2.5-2.5 5 5 M16 8.5h.2"),
        MEDIA("M5 4.5h14v15H5z M10 9l5 3-5 3z"),
        MUSIC("M10 16V6l9-2v10 M10 9l9-2 M10 16a2.5 2 0 1 1-2.5-2h2.5 M19 14a2.5 2 0 1 1-2.5-2H19"),
        ARCHIVE("M4 5h16v4H4z M5.5 9v10h13V9 M10 12h4"),
        STACK("M3 8l9-4 9 4-9 4z M3.5 12l8.5 4 8.5-4 M3.5 16l8.5 4 8.5-4"),
        SEARCH("M16.5 10.5a6 6 0 1 0-12 0a6 6 0 0 0 12 0z M15 15l4.8 4.8"),
        MORE("M5.5 12h.6 M11.7 12h.6 M18 12h.6"), NEXT("M9 6l6 6-6 6"),
        DOWN("M6.5 9.5l5.5 5 5.5-5"), CLOSE("M6.5 6.5l11 11 M17.5 6.5l-11 11"),
        PIN("M6 4h12v16l-6-4-6 4z"), PINNED("M6 4h12v16l-6-4-6 4z M9 9l2 2 4-4"),
        UP("M12 19V5 M6 11l6-6 6 6"), ADD("M12 5v14 M5 12h14"),
        EXPAND("M4 9V4h5 M15 4h5v5 M20 15v5h-5 M9 20H4v-5"),
        RESTORE("M9 3v6H3 M21 9h-6V3 M15 21v-6h6 M3 15h6v6"),
        FILTER("M3.5 5h17l-6.6 7.6V20l-3.8-2.3v-5.1z"), SORT("M3 6h18 M3 12h12 M3 18h6");
        final Path path;
        Icon(String data){path=PathParser.createPathFromPathData(data);}
    }
    enum FileKind {
        FOLDER(Icon.FOLDER,"文件夹"),TEXT(Icon.DOC,"文档"),CODE(Icon.CODE,"代码"),IMAGE(Icon.IMAGE,"图片"),
        VIDEO(Icon.MEDIA,"视频"),AUDIO(Icon.MUSIC,"音频"),ARCHIVE(Icon.ARCHIVE,"压缩包"),FILE(Icon.DOC,"文件");
        final Icon icon;final String label;
        FileKind(Icon icon,String label){this.icon=icon;this.label=label;}
        static FileKind of(String name,boolean folder){
            if(folder)return FOLDER;
            int dot=name.lastIndexOf('.');String ext=dot<0?"":name.substring(dot+1).toLowerCase(Locale.ROOT);
            return switch(ext){
                case "md","txt","pdf","rst","doc","docx","odt","rtf","epub","csv","xls","xlsx" -> TEXT;
                case "c","h","cpp","hpp","java","kt","js","jsx","ts","tsx","py","rs","go","sh","css","html","json","xml","toml","yml","yaml","swift","cs" -> CODE;
                case "jpg","jpeg","png","gif","ico","avif","webp","heic","heif","bmp","dng","svg" -> IMAGE;
                case "mp4","mkv","mov","webm","avi","m4v","3gp","3gpp","m2ts","mts","mpeg","mpg" -> VIDEO;
                case "mp3","wav","opus","ogg","flac","m4a" -> AUDIO;
                case "zip","gz","tar","rar","7z","bz2","xz","apk" -> ARCHIVE;
                default -> FILE;
            };
        }
    }
    static int folderResource(String name){
        return switch(name.toLowerCase(Locale.ROOT)){
            case "android" -> R.drawable.twig_folder_android;
            case "dcim","camera","相册" -> R.drawable.twig_folder_dcim;
            case "documents" -> R.drawable.twig_folder_documents;
            case "download","downloads","下载" -> R.drawable.twig_folder_download;
            case "movies","视频" -> R.drawable.twig_folder_movies;
            case "music" -> R.drawable.twig_folder_music;
            case "picture","pictures","图片" -> R.drawable.twig_folder_pictures;
            case "recordings" -> R.drawable.twig_folder_recordings;
            default -> R.drawable.twig_folder;
        };
    }
    Drawable glyph(Icon icon,int color,int size){
        return new Drawable(){
            final Paint p=new Paint(Paint.ANTI_ALIAS_FLAG);
            {p.setStyle(Paint.Style.STROKE);p.setStrokeWidth(icon==Icon.MORE?3.2f:1.7f);
             p.setStrokeJoin(Paint.Join.ROUND);p.setStrokeCap(Paint.Cap.ROUND);p.setColor(color);}
            public void draw(Canvas canvas){
                Rect b=getBounds();float scale=Math.min(b.width(),b.height())/24f;
                int save=canvas.save();canvas.translate(b.exactCenterX()-12*scale,b.exactCenterY()-12*scale);
                canvas.scale(scale,scale);canvas.drawPath(icon.path,p);canvas.restoreToCount(save);
            }
            public int getIntrinsicWidth(){return dp(size);}public int getIntrinsicHeight(){return dp(size);}
            public void setAlpha(int a){p.setAlpha(a);invalidateSelf();}
            public void setColorFilter(ColorFilter f){p.setColorFilter(f);invalidateSelf();}
            public int getOpacity(){return PixelFormat.TRANSLUCENT;}
        };
    }
    ImageButton iconButton(Icon icon,String desc,View.OnClickListener action){
        ImageButton b=new ImageButton(ctx);b.setImageDrawable(glyph(icon,ink,22));
        b.setScaleType(ImageView.ScaleType.CENTER);b.setBackground(press(Color.TRANSPARENT,20));b.setContentDescription(desc);
        b.setOnClickListener(action);b.setLayoutParams(new LinearLayout.LayoutParams(dp(48),dp(48)));return b;
    }
    void tile(ImageView v,FileKind kind){
        int fg,bg;
        switch(kind){
            case FOLDER: case ARCHIVE: fg=folder;bg=folderBg;break;
            case AUDIO: case VIDEO: case IMAGE: fg=violet;bg=violetBg;break;
            case CODE: fg=accent;bg=soft;break;
            default: fg=blue;bg=blueBg;
        }
        v.setBackground(shape(bg,11));v.setImageDrawable(glyph(kind.icon,fg,22));v.setScaleType(ImageView.ScaleType.CENTER);
    }
}
