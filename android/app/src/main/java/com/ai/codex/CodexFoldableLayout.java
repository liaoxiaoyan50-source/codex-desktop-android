package com.ai.codex;

import android.app.Activity;
import android.content.Context;
import android.content.SharedPreferences;
import android.content.pm.PackageManager;
import android.hardware.Sensor;
import android.hardware.SensorManager;
import android.os.Build;
import android.system.ErrnoException;
import android.system.Os;
import android.system.OsConstants;
import android.system.StructStat;
import android.util.AtomicFile;
import android.util.Log;
import android.view.DisplayCutout;
import android.view.RoundedCorner;
import android.view.View;
import android.view.WindowInsets;
import androidx.window.WindowSdkExtensions;
import androidx.window.layout.WindowInfoTracker;
import org.json.JSONException;
import org.json.JSONObject;
import java.io.File;
import java.io.FileOutputStream;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.util.Arrays;

/** Publishes physical folding capability and window edges to the guest display helpers. */
public final class CodexFoldableLayout {
    private static final String PREFERENCES = "codex-foldable-layout";
    private static final String DETECTED = "folding-capability-observed";

    private CodexFoldableLayout() {}

    private static SharedPreferences preferences(Context context) {
        return context.getSharedPreferences(PREFERENCES, Context.MODE_PRIVATE);
    }

    static void remember(Context context) {
        SharedPreferences preferences = preferences(context);
        if (!preferences.getBoolean(DETECTED, false)) preferences.edit().putBoolean(DETECTED, true).apply();
    }

    public static boolean isFoldable(Context context) {
        if (preferences(context).getBoolean(DETECTED, false)) return true;
        boolean detected = false;
        try {
            detected = context.getPackageManager().hasSystemFeature(PackageManager.FEATURE_SENSOR_HINGE_ANGLE);
            if (!detected) {
                SensorManager sensors = context.getSystemService(SensorManager.class);
                detected = sensors != null && sensors.getDefaultSensor(Sensor.TYPE_HINGE_ANGLE) != null;
            }
        } catch (RuntimeException | LinkageError unavailable) {
            // Some OEM sensor services reject queries independently of window support.
        }
        try {
            if (!detected && WindowSdkExtensions.getInstance().getExtensionVersion() >= 6) {
                detected = !WindowInfoTracker.getOrCreate(context).getSupportedPostures().isEmpty();
            }
        } catch (RuntimeException | LinkageError unavailable) {
            // An older or incomplete OEM extension can still report a FoldingFeature later.
        }
        if (detected) remember(context);
        return detected;
    }

    public static File directory(Context context) throws IOException {
        File directory = new File(context.getFilesDir(), "display-layout");
        try {
            try { Os.mkdir(directory.getPath(), 0700); }
            catch (ErrnoException exists) { if (exists.errno != OsConstants.EEXIST) throw exists; }
            StructStat state = Os.lstat(directory.getPath());
            if (!OsConstants.S_ISDIR(state.st_mode) || state.st_uid != android.os.Process.myUid()) {
                throw new IOException("Display layout directory is not app-owned");
            }
            return directory;
        } catch (ErrnoException error) {
            throw new IOException("Cannot prepare display layout directory", error);
        }
    }

    public static synchronized File initialize(Context context) throws IOException {
        File directory = directory(context);
        File target = new File(directory, "layout.json");
        // Activity publication owns current window geometry. Preserve it during service startup.
        if (!target.exists()) write(target, isFoldable(context), new int[4]);
        return directory;
    }

    public static synchronized boolean publish(Activity activity, boolean hasFoldingFeature) {
        if (hasFoldingFeature) remember(activity);
        boolean foldable = isFoldable(activity);
        int[] edges = new int[4];
        if (foldable) {
            View decor = activity.getWindow().getDecorView();
            WindowInsets insets = decor.getRootWindowInsets();
            if (insets != null) {
                DisplayCutout cutout = insets.getDisplayCutout();
                if (cutout != null) {
                    edges[0] = cutout.getSafeInsetLeft();
                    edges[1] = cutout.getSafeInsetTop();
                    edges[2] = cutout.getSafeInsetRight();
                    edges[3] = cutout.getSafeInsetBottom();
                }
                if (Build.VERSION.SDK_INT >= 31) Api31.includeCorners(insets, edges);
            }
        }
        try { write(new File(directory(activity), "layout.json"), foldable, edges); }
        catch (IOException error) { Log.w("Codex-Foldable", "Could not publish display layout", error); }
        return foldable;
    }

    private static void write(File target, boolean foldable, int[] edges) throws IOException {
        byte[] bytes;
        try {
            JSONObject insets = new JSONObject();
            String[] names = {"left", "top", "right", "bottom"};
            for (int index = 0; index < names.length; index++) insets.put(names[index], Math.max(0, edges[index]));
            JSONObject layout = new JSONObject().put("schema", "codex.foldable-layout.v1")
                    .put("foldable", foldable).put("insets", insets);
            if (foldable && "2608BPX34C".equals(Build.MODEL)) layout.put("xiaomi18Fold", true);
            bytes = (layout.toString() + "\n").getBytes(StandardCharsets.UTF_8);
        } catch (JSONException error) { throw new IOException("Cannot encode display layout", error); }
        try {
            StructStat state = Os.lstat(target.getPath());
            if (!OsConstants.S_ISREG(state.st_mode) || state.st_uid != android.os.Process.myUid()
                    || state.st_nlink != 1 || state.st_size > 4096) throw new IOException("Invalid display layout file");
            if (Arrays.equals(Files.readAllBytes(target.toPath()), bytes)) return;
        } catch (ErrnoException absent) {
            if (absent.errno != OsConstants.ENOENT) throw new IOException("Cannot inspect display layout", absent);
        }
        AtomicFile atomic = new AtomicFile(target);
        FileOutputStream output = null;
        try {
            output = atomic.startWrite();
            output.write(bytes);
            Os.fchmod(output.getFD(), 0600);
            atomic.finishWrite(output);
        } catch (IOException | ErrnoException error) {
            if (output != null) atomic.failWrite(output);
            throw new IOException("Cannot publish display layout", error);
        }
    }

    private static final class Api31 {
        static void includeCorners(WindowInsets insets, int[] edges) {
            for (int position = RoundedCorner.POSITION_TOP_LEFT; position <= RoundedCorner.POSITION_BOTTOM_LEFT; position++) {
                RoundedCorner corner = insets.getRoundedCorner(position);
                if (corner == null) continue;
                int radius = corner.getRadius();
                int horizontal = position == RoundedCorner.POSITION_TOP_LEFT
                        || position == RoundedCorner.POSITION_BOTTOM_LEFT ? 0 : 2;
                int vertical = position == RoundedCorner.POSITION_TOP_LEFT
                        || position == RoundedCorner.POSITION_TOP_RIGHT ? 1 : 3;
                edges[horizontal] = Math.max(edges[horizontal], radius);
                edges[vertical] = Math.max(edges[vertical], radius);
            }
        }
    }
}
