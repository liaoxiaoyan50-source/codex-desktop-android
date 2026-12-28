package com.ai.codex.picker;

import android.app.*;
import android.widget.*;
import java.io.File;
import java.util.*;
import java.util.function.Function;

final class PickerSortDialog {
    private final Activity owner;private final PickerStyle ui;private final PickerOrder.Store orders;
    private final Function<File,String> pathLabel;private final Runnable changed;
    PickerSortDialog(Activity owner,PickerStyle ui,PickerOrder.Store orders,Function<File,String> pathLabel,Runnable changed){
        this.owner=owner;this.ui=ui;this.orders=orders;this.pathLabel=pathLabel;this.changed=changed;
    }
    void show(File dir){
        PickerOrder initial=orders.forDir(dir);PickerOrder.Key[] selected={initial.key()};
        ScrollView scroll=new ScrollView(owner);LinearLayout body=ui.column();ui.pad(body,20,6,16,4);scroll.addView(body);
        TextView path=ui.text(pathLabel.apply(dir),13,ui.muted,false);body.addView(path);
        Map<PickerOrder.Key,RadioButton> radios=new EnumMap<>(PickerOrder.Key.class);
        for(PickerOrder.Key[] pair:new PickerOrder.Key[][]{{PickerOrder.Key.NAME,PickerOrder.Key.SIZE},{PickerOrder.Key.DATE,PickerOrder.Key.TYPE}}){
            LinearLayout line=ui.row();body.addView(line);for(PickerOrder.Key key:pair){
                RadioButton b=new RadioButton(owner);b.setText(key.label);b.setMinHeight(ui.dp(48));b.setChecked(key==selected[0]);
                line.addView(b,ui.flex());radios.put(key,b);
                b.setOnClickListener(v->{selected[0]=key;radios.forEach((k,button)->button.setChecked(key==k));});
            }
        }
        CheckBox only=check(body,"仅应用于此文件夹",orders.isLocal(dir)),reverse=check(body,"逆向排序",initial.reverse());
        new AlertDialog.Builder(owner).setTitle("排序方式").setView(scroll).setNegativeButton("取消",null)
            .setNeutralButton("管理",(d,w)->manage()).setPositiveButton("确定",(d,w)->{
                orders.save(dir,new PickerOrder(selected[0],reverse.isChecked()),only.isChecked());changed.run();
            }).show();
    }
    private CheckBox check(LinearLayout body,String label,boolean value){
        CheckBox b=new CheckBox(owner);b.setText(label);b.setMinHeight(ui.dp(48));b.setChecked(value);body.addView(b);return b;
    }
    private void manage(){
        List<String> keys=orders.folders();AlertDialog.Builder d=new AlertDialog.Builder(owner).setTitle("管理文件夹排序");
        if(keys.isEmpty()){d.setMessage("尚未给任何文件夹单独设置排序。").setPositiveButton("关闭",null).show();return;}
        String[] labels=new String[keys.size()];boolean[] remove=new boolean[keys.size()];
        for(int i=0;i<keys.size();i++){File f=new File(keys.get(i));PickerOrder s=orders.forDir(f);
            labels[i]=pathLabel.apply(f)+"\n"+s.key().label+(s.reverse()?" · 逆向":" · 正向");}
        d.setMultiChoiceItems(labels,remove,(dialog,i,on)->remove[i]=on).setNegativeButton("取消",null)
            .setPositiveButton("恢复默认排序",(dialog,w)->{List<String> selected=new ArrayList<>();
                for(int i=0;i<keys.size();i++)if(remove[i])selected.add(keys.get(i));orders.clear(selected);changed.run();}).show();
    }
}
