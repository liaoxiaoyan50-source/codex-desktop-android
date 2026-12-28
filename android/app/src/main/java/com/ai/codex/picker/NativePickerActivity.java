package com.ai.codex.picker;

import android.app.*;
import android.content.*;
import android.content.res.ColorStateList;
import android.graphics.*;
import android.os.Bundle;
import android.text.*;
import android.view.*;
import android.view.inputmethod.*;
import android.widget.*;
import java.io.*;
import java.util.*;
import java.util.concurrent.*;

/** Application-modal tree picker. Each disclosure, bookmark and media action is independent of selection. */
public final class NativePickerActivity extends Activity {
    private final ExecutorService io=Executors.newSingleThreadExecutor(),mediaIo=Executors.newSingleThreadExecutor();
    private final PickerTree tree=new PickerTree();
    private final Set<File> pending=new HashSet<>();
    private final LinkedHashSet<String> chosen=new LinkedHashSet<>();
    private List<PickerTree.Row> visible=Collections.emptyList();
    private List<PickerBookmarks.Place> places=Collections.emptyList();
    private boolean project,bookPage;private int generation;
    private String requestId;private File focus;private PickPaths paths;private PickerBookmarks books;
    private PickerStyle ui;private FrameLayout deck;private LinearLayout browser;private ListView treeList,bookList;
    private TreeAdapter rows;private BookAdapter pins;private TextView location,status;
    private Button bookButton,ok;private ImageButton up,star;private PickerMedia preview;
    private PickerWindow pickerWindow;private PickerThumbnails thumbs;private PickerOrder.Store orders;
    private PickerSortDialog sortDialog;private LinearLayout handle,filterBar;private EditText filterInput;
    private ImageButton clearFilter;private TextView noBooks;private boolean filtering;
    private PickerFilter filter=new PickerFilter("");
    private final java.text.DateFormat dates=new java.text.SimpleDateFormat("yy-MM-dd HH:mm",Locale.getDefault());
    @Override protected void onCreate(Bundle state){
        super.onCreate(state);
        try{
            requestId=getIntent().getStringExtra("id");String mode=getIntent().getStringExtra("mode");
            if(!PickerWire.validId(requestId)||!("project".equals(mode)||"refs".equals(mode)))throw new IOException("选择请求已过期");
            project="project".equals(mode);paths=PickerStorage.paths(this,getIntent().getBooleanExtra("shared",false));
            books=new PickerBookmarks(paths,PickerStorage.prefs(this));ui=new PickerStyle(this);
            thumbs=new PickerThumbnails(ui,paths);orders=new PickerOrder.Store(getSharedPreferences("picker-sort",MODE_PRIVATE));
            sortDialog=new PickerSortDialog(this,ui,orders,this::pretty,this::render);
            String start=state==null?getIntent().getStringExtra("start"):state.getString("root");
            File root;try{root=paths.directory(start);}catch(IOException e){root=paths.local;}
            tree.reset(root);focus=root;
            if(state!=null){
                ArrayList<String> open=state.getStringArrayList("open"),refs=state.getStringArrayList("refs");
                if(open!=null){tree.expanded.clear();for(String s:open){File dir=new File(s);if(dir.toPath().startsWith(root.toPath()))tree.expanded.add(dir);}}
                if(refs!=null)chosen.addAll(refs);
                try{File d=paths.directory(state.getString("focus"));if(d.toPath().startsWith(root.toPath()))focus=d;}catch(IOException ignored){}
                bookPage=state.getBoolean("bookPage");
            }
            setResult(RESULT_CANCELED,new Intent().putExtra("id",requestId));
            if(android.os.Build.VERSION.SDK_INT>=33)getOnBackInvokedDispatcher().registerOnBackInvokedCallback(
                android.window.OnBackInvokedDispatcher.PRIORITY_DEFAULT,this::back);
            build();
            if(state!=null&&state.getBoolean("filtering")){setFilter(true,false);filterInput.setText(state.getString("query",""));}render();
            if(state!=null && state.getString("media")!=null)showMedia(new File(state.getString("media")),state.getInt("position"));
        }catch(Exception e){notice(e);finish();}
    }
    private int dp(int n){return ui.dp(n);}
    private void build(){
        deck=new FrameLayout(this);deck.setFocusableInTouchMode(true);setContentView(deck);
        browser=ui.column();deck.addView(browser,-1,-1);
        LinearLayout head=ui.row();ui.pad(head,14,4,4,4);browser.addView(head);
        handle=ui.column();handle.setGravity(Gravity.CENTER_VERTICAL);handle.setMinimumHeight(dp(48));head.addView(handle,ui.flex());
        TextView title=ui.text(project?"选择项目目录":"引用文件和文件夹",19,ui.ink,true);ui.oneLine(title);handle.addView(title);
        TextView hint=ui.text(project?"箭头展开，点名称选中目录":"点媒体预览，勾选以引用",12,ui.muted,false);ui.oneLine(hint);handle.addView(hint);
        filterBar=ui.row();filterBar.setVisibility(View.GONE);head.addView(filterBar,ui.flex());
        filterInput=new EditText(this);filterInput.setSingleLine();filterInput.setTextSize(16);filterInput.setTextColor(ui.ink);
        filterInput.setHintTextColor(ui.muted);filterInput.setHint("过滤名称");filterInput.setContentDescription("过滤名称");
        filterInput.setFilters(new InputFilter[]{new InputFilter.LengthFilter(256)});
        filterInput.setImeOptions(EditorInfo.IME_ACTION_SEARCH|EditorInfo.IME_FLAG_NO_EXTRACT_UI);
        filterBar.addView(filterInput,ui.flex());clearFilter=ui.iconButton(PickerStyle.Icon.CLOSE,"关闭过滤",v->{
            if(filterInput.length()>0)filterInput.setText("");else setFilter(false,false);
        });filterBar.addView(clearFilter);
        filterInput.addTextChangedListener(new TextWatcher(){
            public void beforeTextChanged(CharSequence s,int st,int count,int after){}
            public void afterTextChanged(Editable s){}
            public void onTextChanged(CharSequence s,int st,int before,int count){
                filter=new PickerFilter(s.toString());clearFilter.setContentDescription(s.length()==0?"关闭过滤":"清空过滤");if(rows!=null)render();
            }
        });
        filterInput.setOnEditorActionListener((v,id,event)->{if(id!=EditorInfo.IME_ACTION_SEARCH)return false;hideIme();return true;});
        bookButton=ui.action("书签",false,v->{bookPage=!bookPage;render();});head.addView(bookButton);
        pickerWindow=new PickerWindow(this,ui,deck,handle);head.addView(pickerWindow.toggleButton());
        head.addView(ui.iconButton(PickerStyle.Icon.MORE,"更多选项",this::more));
        LinearLayout bar=ui.row();bar.setBackgroundColor(ui.band);ui.pad(bar,2,0,2,0);browser.addView(bar,-1,dp(48));
        up=ui.iconButton(PickerStyle.Icon.UP,"上一级目录",v->{File parent=tree.root.getParentFile();if(parent!=null)jump(parent);});bar.addView(up);
        location=ui.text("",13,ui.muted,true);ui.oneLine(location);location.setEllipsize(android.text.TextUtils.TruncateAt.START);bar.addView(location,ui.flex());
        star=ui.iconButton(PickerStyle.Icon.PIN,"收藏当前目录",v->togglePin());bar.addView(star);
        FrameLayout body=new FrameLayout(this);browser.addView(body,new LinearLayout.LayoutParams(-1,0,1));
        treeList=list();bookList=list();body.addView(treeList);body.addView(bookList);
        noBooks=ui.text("没有匹配的书签",14,ui.muted,false);noBooks.setGravity(Gravity.CENTER);body.addView(noBooks,-1,-1);
        rows=new TreeAdapter();pins=new BookAdapter();treeList.setAdapter(rows);bookList.setAdapter(pins);
        View line=new View(this);line.setBackgroundColor(ui.line);browser.addView(line,-1,dp(1));
        LinearLayout foot=ui.row();ui.pad(foot,12,4,8,4);browser.addView(foot);
        status=ui.text("",13,ui.muted,true);ui.oneLine(status);status.setGravity(Gravity.CENTER_VERTICAL);status.setMinHeight(dp(48));
        status.setOnClickListener(v->review());foot.addView(status,ui.flex());foot.addView(ui.action("取消",false,v->finish()));
        ok=ui.action("",true,v->confirm());foot.addView(ok);
        deck.requestFocus();
    }
    private void more(View anchor){
        PopupMenu popup=new PopupMenu(this,anchor,Gravity.END);popup.setForceShowIcon(true);
        popup.getMenu().add(0,1,0,filtering?"结束过滤":"过滤").setIcon(ui.glyph(PickerStyle.Icon.FILTER,ui.ink,20))
                .setOnMenuItemClickListener(i->{setFilter(!filtering,true);return true;});
        if(!bookPage){popup.getMenu().add(0,2,1,"排序方式").setIcon(ui.glyph(PickerStyle.Icon.SORT,ui.ink,20))
                .setOnMenuItemClickListener(i->{hideIme();sortDialog.show(focus);return true;});
            if(project)popup.getMenu().add(0,3,2,"新建文件夹").setIcon(ui.glyph(PickerStyle.Icon.ADD,ui.ink,20))
                .setOnMenuItemClickListener(i->{hideIme();newFolder();return true;});}
        popup.show();
    }
    private void hideIme(){
        InputMethodManager ime=getSystemService(InputMethodManager.class);
        if(ime!=null)ime.hideSoftInputFromWindow(filterInput.getWindowToken(),0);
    }
    private void setFilter(boolean enabled,boolean focusInput){
        filtering=enabled;handle.setVisibility(enabled?View.GONE:View.VISIBLE);bookButton.setVisibility(enabled?View.GONE:View.VISIBLE);
        filterBar.setVisibility(enabled?View.VISIBLE:View.GONE);
        if(!enabled){hideIme();deck.requestFocus();filterInput.setText("");}
        else if(focusInput){filterInput.requestFocus();filterInput.post(()->{InputMethodManager ime=getSystemService(InputMethodManager.class);
            if(ime!=null && filterInput.hasFocus() && filtering)ime.showSoftInput(filterInput,InputMethodManager.SHOW_IMPLICIT);});}
        render();
    }
    private ListView list(){ListView l=new ListView(this);l.setDivider(null);l.setCacheColorHint(0);l.setSelector(android.R.color.transparent);return l;}
    private void render(){
        if(isFinishing()||isDestroyed())return;
        if(bookPage){places=books.entries();if(!filter.pattern.isEmpty())places.removeIf(p->!filter.matches(p.name()));
            pins.notifyDataSetChanged();}else{visible=tree.view(filter,orders::forDir,this::read);rows.notifyDataSetChanged();}
        noBooks.setVisibility(bookPage&&places.isEmpty()?View.VISIBLE:View.GONE);
        treeList.setVisibility(bookPage?View.GONE:View.VISIBLE);bookList.setVisibility(bookPage?View.VISIBLE:View.GONE);
        bookButton.setText(bookPage?"目录树":"书签");location.setText(bookPage?"常用位置与收藏":pretty(focus));
        up.setVisibility(bookPage?View.GONE:View.VISIBLE);boolean canUp=false;
        try{canUp=!tree.root.equals(paths.rootOf(tree.root));}catch(IOException ignored){}
        up.setEnabled(canUp);up.setAlpha(canUp?1f:.35f);
        star.setVisibility(bookPage?View.GONE:View.VISIBLE);boolean saved=books.isDefault(focus)||books.isCustom(focus);
        star.setImageDrawable(ui.glyph(saved?PickerStyle.Icon.PINNED:PickerStyle.Icon.PIN,ui.accent,21));
        star.setContentDescription(books.isDefault(focus)?"内置书签":saved?"移除当前目录书签":"收藏当前目录");
        star.setEnabled(!books.isDefault(focus));
        status.setText(project?display(focus):chosen.isEmpty()?"尚未选择":"查看已选 · "+chosen.size());
        status.setClickable(!project&&!chosen.isEmpty());status.setFocusable(!project&&!chosen.isEmpty());
        ok.setText(project?"使用此文件夹":"引用（"+chosen.size()+"）");
        ok.setEnabled(project?focus.canWrite():!chosen.isEmpty());ok.setAlpha(ok.isEnabled()?1:.45f);
    }
    private String display(File f){
        if(f.equals(paths.local))return "本机项目";if(f.equals(paths.phone))return "SDCard";
        if(f.equals(paths.termux))return "Termux 根目录";
        return f.getName();
    }
    private String pretty(File f){
        File root;
        try{root=paths.rootOf(f);String rel=root.toPath().relativize(f.toPath()).toString();
            return display(root)+(rel.isEmpty()?"":" / "+rel);
        }catch(Exception e){return f.getName();}
    }
    private void read(File dir){
        if(!pending.add(dir))return;int serial=generation;PickerOrder rule=orders.forDir(dir);PickerTree.Listing cached=tree.cached(dir);
        io.execute(()->{List<PickerTree.Entry> result=Collections.emptyList();String error=null;
            try{result=cached==null?PickerTree.read(paths,dir,project,null):new ArrayList<>(cached.entries());
                result.sort(rule.comparator());}catch(Exception e){error="此目录无法读取";}
            List<PickerTree.Entry> found=result;String reason=error;
            runOnUiThread(()->{if(isDestroyed()||isFinishing()||serial!=generation)return;pending.remove(dir);tree.loaded(dir,found,rule,reason);render();});
        });
    }
    private void jump(File f){
        try{File target=paths.directory(f.getPath());generation++;pending.clear();tree.reset(target);focus=target;
            boolean leaveBookFilter=bookPage&&filtering;bookPage=false;if(leaveBookFilter)setFilter(false,false);else render();treeList.setSelection(0);
        }catch(IOException e){notice(e);}
    }
    private void branch(File f){
        if(!tree.expanded.contains(f)&&tree.expanded.size()>=96){notice("请先收起一些目录");return;}
        tree.toggle(f);if(!project)focus=f;render();
    }
    private void choose(File f){
        if(!chosen.remove(f.getPath())){if(chosen.size()>=PickPaths.LIMIT){notice("一次最多引用 "+PickPaths.LIMIT+" 项");return;}chosen.add(f.getPath());}
        render();
    }
    private void togglePin(){
        try{if(books.isCustom(focus))books.remove(focus);else books.pin(focus);render();}catch(Exception e){notice(e);}
    }
    private void openPlace(PickerBookmarks.Place p){
        if(p.dir()==null){notice(p.termux()?"内置 Termux 尚未就绪":"请在 Android 工具中开启共享存储访问");return;}
        if(!p.dir().exists()&&!p.custom()&&!p.termux()&&paths.phone!=null&&p.dir().toPath().startsWith(paths.phone.toPath())){
            new AlertDialog.Builder(this).setTitle("此目录尚未创建").setMessage(p.detail()).setNegativeButton("取消",null)
                .setPositiveButton("创建并打开",(d,w)->{try{File parent=paths.directory(paths.phone.getPath());
                    for(java.nio.file.Path part:paths.phone.toPath().relativize(p.dir().toPath())){File child=new File(parent,part.toString());
                        parent=child.exists()?paths.directory(child.getPath()):paths.createFolder(parent,part.toString());}jump(parent);
                }catch(Exception e){notice(e);}}).show();return;
        }
        jump(p.dir());
    }
    private void newFolder(){
        EditText input=new EditText(this);input.setSingleLine();input.setHint("文件夹名称");LinearLayout wrap=ui.column();ui.pad(wrap,20,4,20,0);wrap.addView(input);
        File parent=focus;AlertDialog d=new AlertDialog.Builder(this).setTitle("在「"+display(parent)+"」新建").setView(wrap)
                .setNegativeButton("取消",null).setPositiveButton("创建",null).create();
        d.setOnShowListener(x->d.getButton(-1).setOnClickListener(v->{try{File created=paths.createFolder(parent,input.getText().toString().trim());
            tree.forget(parent);tree.expanded.add(parent);focus=created;bookPage=false;d.dismiss();render();
        }catch(Exception e){input.setError(e.getMessage());}}));d.show();
    }
    private void review(){
        if(project||chosen.isEmpty())return;String[] all=chosen.toArray(new String[0]),labels=new String[all.length];boolean[] keep=new boolean[all.length];
        Arrays.fill(keep,true);for(int i=0;i<all.length;i++)labels[i]=pretty(new File(all[i]));
        new AlertDialog.Builder(this).setTitle("已选项目").setMultiChoiceItems(labels,keep,(d,i,on)->keep[i]=on)
            .setNegativeButton("取消",null).setPositiveButton("完成",(d,w)->{for(int i=0;i<all.length;i++)if(!keep[i])chosen.remove(all[i]);render();}).show();
    }
    private void showMedia(File file,int pos){
        try{file=paths.checked(file.getPath());PickerStyle.FileKind kind=PickerStyle.FileKind.of(file.getName(),false);
            if(kind!=PickerStyle.FileKind.IMAGE&&kind!=PickerStyle.FileKind.VIDEO)return;
            if(filtering)hideIme();preview=new PickerMedia(this,ui,paths,file,kind==PickerStyle.FileKind.VIDEO,mediaIo,this::closeMedia,pos,pickerWindow);
            browser.setVisibility(View.GONE);deck.addView(preview,-1,-1);
        }catch(Exception e){notice(e);}
    }
    private void closeMedia(){if(preview!=null){preview.close();deck.removeView(preview);preview=null;browser.setVisibility(View.VISIBLE);render();}}
    private void confirm(){
        ArrayList<String> result=project?new ArrayList<>(Collections.singleton(focus.getPath())):new ArrayList<>(chosen);
        try{paths.selection(project?"project":"refs",result);setResult(RESULT_OK,new Intent().putExtra("id",requestId).putStringArrayListExtra("paths",result));finish();}
        catch(Exception e){chosen.removeIf(s->{try{paths.checked(s);return false;}catch(IOException gone){return true;}});notice(e);render();}
    }
    private void notice(Exception e){notice(e.getMessage()==null?"操作未完成":e.getMessage());}
    private void notice(String s){Toast.makeText(this,s,Toast.LENGTH_LONG).show();}
    private void back(){if(preview!=null)closeMedia();else if(filtering)setFilter(false,false);else if(bookPage){bookPage=false;render();}else finish();}
    @Override public void onBackPressed(){back();}
    @Override protected void onPause(){if(preview!=null)preview.background();super.onPause();}
    @Override protected void onResume(){super.onResume();if(preview!=null)preview.foreground();}
    @Override protected void onDestroy(){if(preview!=null)preview.close();if(thumbs!=null)thumbs.close();io.shutdownNow();mediaIo.shutdownNow();super.onDestroy();}
    @Override protected void onSaveInstanceState(Bundle b){
        super.onSaveInstanceState(b);if(tree.root==null)return;b.putString("root",tree.root.getPath());b.putString("focus",focus.getPath());
        ArrayList<String> open=new ArrayList<>();for(File f:tree.expanded)open.add(f.getPath());b.putStringArrayList("open",open);
        b.putStringArrayList("refs",new ArrayList<>(chosen));b.putBoolean("bookPage",bookPage);
        b.putBoolean("filtering",filtering);if(filtering)b.putString("query",filterInput.getText().toString());
        if(preview!=null){b.putString("media",preview.file.getPath());b.putInt("position",preview.position());}
    }
    private final class TreeAdapter extends BaseAdapter {
        public int getCount(){return visible.size();}public PickerTree.Row getItem(int p){return visible.get(p);}public long getItemId(int p){return p;}
        public int getViewTypeCount(){return 2;}public int getItemViewType(int p){return getItem(p).note()==null?0:1;}
        public boolean isEnabled(int p){return getItem(p).note()==null;}public boolean areAllItemsEnabled(){return false;}
        public View getView(int pos,View old,ViewGroup parent){PickerTree.Row row=getItem(pos);
            if(row.note()!=null){TextView t=old==null?ui.text("",13,ui.muted,false):(TextView)old;
                ui.pad(t,32+Math.min(5,row.depth())*10,8,4,8);t.setText(row.note());return t;}
            EntryRow line=old==null?new EntryRow():(EntryRow)old;line.bind(row);return line;
        }
    }
    private final class EntryRow extends LinearLayout {
        final ImageButton arrow=ui.iconButton(PickerStyle.Icon.NEXT,"",v->{});
        final PickerThumbnails.Slot icon=thumbs.new Slot();
        final TextView name=ui.text("",15,ui.ink,true),meta=ui.text("",12,ui.muted,false);
        final CompoundButton tick=project?new RadioButton(NativePickerActivity.this):new CheckBox(NativePickerActivity.this);
        final Paint guide=new Paint(Paint.ANTI_ALIAS_FLAG);int depth;
        EntryRow(){super(NativePickerActivity.this);setGravity(Gravity.CENTER_VERTICAL);setMinimumHeight(dp(49));setWillNotDraw(false);
            guide.setColor(ui.line);guide.setStrokeWidth(dp(1));addView(arrow,dp(40),dp(48));addView(icon,dp(38),dp(38));
            LinearLayout n=ui.column();ui.pad(n,8,0,0,0);ui.oneLine(name);ui.oneLine(meta);n.addView(name);n.addView(meta);addView(n,ui.flex());
            tick.setButtonTintList(new ColorStateList(new int[][]{{android.R.attr.state_checked},{}},new int[]{ui.accent,ui.muted}));addView(tick,dp(44),dp(48));}
        protected void onDraw(Canvas canvas){super.onDraw(canvas);for(int i=0;i<Math.min(depth,5);i++){int x=dp(8+i*10);canvas.drawLine(x,0,x,getHeight(),guide);}}
        void bind(PickerTree.Row r){
            PickerTree.Entry e=r.item();File f=e.file();boolean dir=e.folder();depth=r.depth();ui.pad(this,Math.min(5,depth)*10+2,0,2,0);
            boolean active=project?f.equals(focus):chosen.contains(f.getPath());setBackground(ui.press(active?ui.soft:ui.surface,6));
            String title=display(f);name.setText(title);PickerStyle.FileKind kind=PickerStyle.FileKind.of(f.getName(),dir);
            boolean media=kind==PickerStyle.FileKind.IMAGE||kind==PickerStyle.FileKind.VIDEO;
            icon.bind(media?new PickerThumbnails.Key(f,e.bytes(),e.modified(),kind==PickerStyle.FileKind.VIDEO):null,
                dir?getDrawable(PickerStyle.folderResource(f.getName())):ui.glyph(kind.icon,media?ui.violet:ui.blue,20),dir);
            String details=dir?"":kind.label+"  ·  "+android.text.format.Formatter.formatShortFileSize(NativePickerActivity.this,e.bytes());
            if(e.modified()>0 && (!dir || orders.forDir(f.getParentFile()).key()==PickerOrder.Key.DATE))
                details+=(details.isEmpty()?"":"  ·  ")+dates.format(new Date(e.modified()));
            meta.setText(details);meta.setVisibility(details.isEmpty()?View.GONE:View.VISIBLE);arrow.setVisibility(dir?View.VISIBLE:View.INVISIBLE);
            boolean open=tree.expanded.contains(f);arrow.setImageDrawable(ui.glyph(open?PickerStyle.Icon.DOWN:PickerStyle.Icon.NEXT,ui.muted,14));
            arrow.setContentDescription((open?"收起 ":"展开 ")+title);arrow.setOnClickListener(v->branch(f));
            tick.setChecked(active);tick.setContentDescription("选择"+(dir?"文件夹 ":"文件 ")+title);
            tick.setOnClickListener(v->{if(project){focus=f;render();}else choose(f);});
            setOnClickListener(v->{if(dir){if(project){focus=f;render();}else branch(f);}
                else if(kind==PickerStyle.FileKind.IMAGE||kind==PickerStyle.FileKind.VIDEO)showMedia(f,0);else choose(f);});
        }
    }
    private final class BookAdapter extends BaseAdapter {
        public int getCount(){return places.size();}public PickerBookmarks.Place getItem(int p){return places.get(p);}public long getItemId(int p){return p;}
        public View getView(int pos,View old,ViewGroup parent){
            PickerBookmarks.Place p=getItem(pos);LinearLayout row=ui.row();ui.pad(row,14,3,4,3);row.setMinimumHeight(dp(52));row.setBackground(ui.press(ui.surface,6));
            ImageView badge=new ImageView(NativePickerActivity.this);badge.setScaleType(ImageView.ScaleType.FIT_CENTER);
            badge.setImageDrawable(getDrawable(PickerStyle.folderResource(p.dir()==null?p.name():p.dir().getName())));
            row.addView(badge,dp(30),dp(40));LinearLayout n=ui.column();ui.pad(n,8,0,0,0);
            TextView title=ui.text(p.name(),15,ui.ink,true),subtitle=ui.text(p.detail(),12,ui.muted,false);ui.oneLine(title);ui.oneLine(subtitle);
            n.addView(title);n.addView(subtitle);row.addView(n,ui.flex());row.setOnClickListener(v->openPlace(p));
            if(p.custom())row.addView(ui.iconButton(PickerStyle.Icon.CLOSE,"移除书签 "+p.name(),v->{books.remove(p.dir());render();}));
            return row;
        }
    }
}
