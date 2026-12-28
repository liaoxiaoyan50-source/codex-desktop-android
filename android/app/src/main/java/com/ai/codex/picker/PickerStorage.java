package com.ai.codex.picker;

import android.content.*;
import android.os.Environment;
import android.os.storage.StorageManager;
import android.os.storage.StorageVolume;
import java.io.*;
import java.nio.charset.StandardCharsets;
import java.nio.file.*;
import java.util.*;

public final class PickerStorage {
    private PickerStorage() {}
    static SharedPreferences prefs(Context c){return c.getSharedPreferences("native-picker",Context.MODE_PRIVATE);}
    static File phoneRoot(Context c) {
        StorageManager storage=c.getSystemService(StorageManager.class);
        if(storage==null)return null;
        for(StorageVolume volume:storage.getStorageVolumes()){
            File dir=volume.getDirectory();
            if(!volume.isPrimary() || dir==null)continue;
            try{return Environment.isExternalStorageManager(dir)?dir:null;}
            catch(IllegalArgumentException | SecurityException unavailable){return null;}
        }
        return null;
    }
    public static PickPaths paths(Context c,boolean shared) throws IOException {
        File local=new File(c.getFilesDir(),"projects"); if(!local.isDirectory()) local=c.getFilesDir();
        return new PickPaths(local,shared?phoneRoot(c):null,null);
    }
    static File embeddedRoot(Context c) {
        if(!"com.ai.codex".equals(c.getPackageName()))return null;
        try {
            File receipt=new File(c.getFilesDir(),"termux-runtime-installed.json");
            if(!receipt.isFile()||receipt.length()>65536)return null;
            org.json.JSONObject row=new org.json.JSONObject(Files.readString(receipt.toPath()));
            if(!"codex.termux.installation.v1".equals(row.optString("schema"))||!"termux".equals(row.optString("backend")))return null;
            File data=c.getDataDir().getCanonicalFile(),r=new File(row.getString("root")).getCanonicalFile();
            return data.equals(r.getParentFile()) && new File(r,"usr").isDirectory()?r:null;
        }catch(Exception unavailable){return null;}
    }
}
