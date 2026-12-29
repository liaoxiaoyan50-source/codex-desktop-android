package com.termux.x11;

import android.app.*;
import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.content.IntentFilter;
import androidx.core.content.ContextCompat;
import android.os.*;
import android.system.Os;
import android.system.ErrnoException;
import android.system.OsConstants;
import android.util.Log;
import com.ai.codex.CodexActivity;
import com.ai.codex.CodexExecutorRuntime;
import com.ai.codex.RuntimeShutdownGate;
import com.ai.codex.RuntimeRecoveryPolicy;
import com.ai.codex.RuntimeRecoveryStore;
import com.ai.codex.RuntimeActivations;
import com.ai.codex.RuntimeClientExit;
import com.ai.codex.SessionTemporaryFiles;
import com.ai.codex.KeyringVault;
import com.ai.codex.CodexConversationMonitor;
import com.ai.codex.CodexLocalTools;
import com.ai.codex.ConversationActivity;
import com.ai.codex.LiveNotifications;
import com.ai.codex.PendingConnectorCallback;
import com.ai.codex.install.GuestIdentity;
import java.io.*;
import java.util.*;

/** Owns the X server and Linux process, independently of the display Activity. */
public final class CodexRuntimeService extends Service {
    public static final String ACTION_STATUS = "com.ai.codex.RUNTIME_STATUS";
    public static final String ACTION_QUERY_STATUS = "com.ai.codex.QUERY_RUNTIME_STATUS";
    public static final String ACTION_START = "com.ai.codex.START_RUNTIME";
    public static final String ACTION_STOP = "stop";
    public static final String EXTRA_PHASE_TIME = "com.ai.codex.PHASE_TIME";
    public static final String EXTRA_STARTUP_LOG = "com.ai.codex.STARTUP_LOG";
    public static final String EXTRA_THREAD = "com.ai.codex.OPEN_THREAD";
    public static final String EXTRA_CONNECTOR_CALLBACK = "com.ai.codex.CONNECTOR_CALLBACK";
    private String phase = "starting", phaseDetail = "";
    private final com.ai.codex.CodexStartupLog startupLog = new com.ai.codex.CodexStartupLog();
    private long phaseAt = SystemClock.elapsedRealtimeNanos(), shutdownRequestedAt;
    private int activeResponses;
    private final Map<String, String> responseStatus = new LinkedHashMap<>();
    private long liveFrame;
    private long liveTextSince;
    private String liveText = "";
    private final Runnable scrollLiveStatus = new Runnable() {
        @Override public void run() {
            if (destroyed || stopping || activeResponses == 0) return;
            liveFrame++;
            getSystemService(NotificationManager.class).notify(1, runtimeNotification());
            mainHandler.postDelayed(this, LiveNotifications.SCROLL_MS);
        }
    };
    private volatile String sessionToken = "";
    private volatile FileObserver readyObserver;
    private volatile CodexConversationMonitor conversations;
    private List<String> conversationCommand;
    private Map<String, String> conversationEnvironment;
    private String pendingThread;
    private final PendingConnectorCallback connectorCallbacks = new PendingConnectorCallback();
    private RuntimeActivations activations;
    private final Object lifecycleLock = new Object();
    private final Handler mainHandler = new Handler(Looper.getMainLooper());
    private java.lang.Process linux;
    private PowerManager.WakeLock wakeLock;
    private Thread worker;
    private java.util.concurrent.CompletableFuture<Void> workspaceClosed = java.util.concurrent.CompletableFuture.completedFuture(null);
    private volatile boolean stopping;
    private final RuntimeShutdownGate shutdownGate = new RuntimeShutdownGate();
    private long shutdownGeneration;
    private boolean restartWorkspace;
    private boolean shutdownComplete;
    private boolean destroyed;
    private boolean xReady;
    private int latestStartId;
    private CodexExecutorRuntime executorRuntime;
    private com.ai.codex.CodexAudioBridge audioBridge;
    private RuntimeRecoveryStore recoveryStore;
    private RuntimeRecoveryPolicy recovery;
    private Runnable pendingLaunch;
    private boolean automaticRecovery;
    private long restartDelay;
    private boolean finishingShutdown;
    private RuntimeShutdownGate.Action pendingShutdownAction;
    private final BroadcastReceiver statusQuery = new BroadcastReceiver() {
        @Override public void onReceive(Context context, Intent intent) { broadcastPhase(); }
    };
    private final BroadcastReceiver phoneLiveChanged = new BroadcastReceiver() {
        @Override public void onReceive(Context context, Intent intent) {
            if (!destroyed) getSystemService(NotificationManager.class).notify(1, runtimeNotification());
        }
    };
    @Override public void onCreate() {
        super.onCreate();
        audioBridge = new com.ai.codex.CodexAudioBridge(this);
        try {
            recoveryStore = new RuntimeRecoveryStore(this);
            recovery = recoveryStore.load();
        } catch (Exception error) {
            Log.e("Codex", "Cannot restore runtime user intent; explicit launch is required", error);
            recovery = recoveryStore == null ? new RuntimeRecoveryPolicy("unavailable") : recoveryStore.empty();
        }
        executorRuntime = newExecutorRuntime();
        NotificationManager manager = getSystemService(NotificationManager.class);
        manager.deleteNotificationChannel("codex.display.v1");
        manager.createNotificationChannel(new NotificationChannel("workspace", "Codex 运行状态", NotificationManager.IMPORTANCE_LOW));
        manager.createNotificationChannel(new NotificationChannel("codex.conversations.v1", "对话", NotificationManager.IMPORTANCE_DEFAULT));
        ContextCompat.registerReceiver(this, statusQuery, new IntentFilter(ACTION_QUERY_STATUS), ContextCompat.RECEIVER_NOT_EXPORTED);
        ContextCompat.registerReceiver(this, phoneLiveChanged, new IntentFilter(LiveNotifications.PHONE_CHANGED), ContextCompat.RECEIVER_NOT_EXPORTED);
    }
    @Override public IBinder onBind(Intent intent) { return null; }
    @Override public int onStartCommand(Intent intent, int flags, int startId) {
        latestStartId = startId;
        startForeground(1, runtimeNotification());
        broadcastPhase();
        String action = intent == null ? null : intent.getAction();
        if (ACTION_STOP.equals(action)) {
            requestStop();
            return START_NOT_STICKY;
        }
        if (intent == null) {
            // Android's sticky recreation contains no replayable launch extras.
            // A persisted explicit Stop or suspended crash burst forbids restart.
            if (worker != null || stopping) return startDisposition();
            long delay = recovery.serviceRecreated(SystemClock.elapsedRealtime());
            if (!saveRecovery()) { beginShutdown(); return START_NOT_STICKY; }
            if (delay < 0) {
                if (recovery.desiredRunning()) publishRecoveryExhausted();
                beginShutdown();
                return START_NOT_STICKY;
            }
            automaticRecovery = true;
            scheduleLaunch(delay);
            return startDisposition();
        }
        boolean prepareOnly = CodexExecutorRuntime.ACTION_PREPARE.equals(action);
        if (!ACTION_START.equals(action) && !prepareOnly) {
            // Display lifecycle events are not restart authority. Ignore obsolete
            // unqualified starts without disturbing an existing running session.
            if (!stopping && worker == null && pendingLaunch == null) beginShutdown();
            else if (shutdownComplete) stopSelfResult(latestStartId);
            return startDisposition();
        }
        if (!prepareOnly) {
            recovery.userStarted(SystemClock.elapsedRealtime(), worker != null && !stopping);
            if (!saveRecovery()) { beginShutdown(); return START_NOT_STICKY; }
            cancelPendingLaunch();
            automaticRecovery = false;
            restartDelay = 0;
        }
        String thread = intent.getStringExtra(EXTRA_THREAD);
        if (thread != null && thread.matches("[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")) pendingThread = thread;
        String callback = intent == null ? null : intent.getStringExtra(EXTRA_CONNECTOR_CALLBACK);
        if (callback != null) {
            intent.removeExtra(EXTRA_CONNECTOR_CALLBACK);
            try {
                PendingConnectorCallback.Offer accepted = connectorCallbacks.offer(callback);
                if (accepted == PendingConnectorCallback.Offer.BUSY) connectorHandoffFailed();
            } catch (IllegalArgumentException error) { connectorHandoffFailed(); }
        }
        if (stopping) {
            restartWorkspace |= !prepareOnly;
            applyShutdownAction(shutdownGate.requestRestart());
            return startDisposition();
        }
        if (prepareOnly) {
            // Deliberate native preparation command. Its failure is explicit;
            // it never starts the old launcher as an implicit fallback.
            prepareNative(executorRuntime);
            return START_NOT_STICKY;
        }
        if (worker == null) launchWorkspace();
        else { openPendingConversation(); openPendingConnectorCallback(); }
        return startDisposition();
    }
    private int startDisposition() { return recovery.permitsRecovery() ? START_STICKY : START_NOT_STICKY; }
    private boolean saveRecovery() {
        try {
            if (recoveryStore == null) throw new IOException("Runtime intent storage is unavailable");
            recoveryStore.save(recovery);
            return true;
        } catch (Exception error) {
            recovery.userStopped();
            cancelPendingLaunch();
            Log.e("Codex", "Cannot persist runtime user intent", error);
            publishPhase("error", "无法保存 Codex 启动状态，请重新打开应用。");
            return false;
        }
    }
    private CodexExecutorRuntime newExecutorRuntime() {
        CodexExecutorRuntime runtime = new CodexExecutorRuntime(this);
        runtime.failure().thenAccept(error -> mainHandler.post(() -> {
            if (!destroyed && runtime == executorRuntime && worker != null && !stopping)
                recoverWorkspace("Codex 本地执行已中断。");
        }));
        runtime.ownerDeath().thenRun(() -> mainHandler.post(() -> retireDeadOwner(runtime)));
        return runtime;
    }
    private void retireDeadOwner(CodexExecutorRuntime runtime) {
        if (destroyed || runtime != executorRuntime) return;
        // Reuse a retry already charged by the Linux exit callback. Persist it
        // BEFORE losing this VM; sticky recreation must not reset the budget.
        long delay = recovery.serviceRecreated(SystemClock.elapsedRealtime());
        if (!saveRecovery()) return;
        cancelPendingLaunch();
        if (delay < 0 && recovery.desiredRunning()) publishRecoveryExhausted();
        else if (delay >= 0) publishPhase("recovering", "本地执行服务已中断，正在恢复 Codex…");
        synchronized (lifecycleLock) { stopping = true; restartWorkspace = false; }
        interruptActivations();
        connectorCallbacks.cancelPending();
        if (audioBridge != null) audioBridge.stop();
        // A reaped owner cannot acknowledge cancellation. Keep its marker and
        // unclean receipt, end only this Java process, and let Android reap its
        // process group. The recreated owner refuses any surviving process.
        try {
            if (!runtime.retireProcessAfterOwnerDeath(() -> {
                Log.w("Codex", "Native owner exited without cleanup; retiring Android runtime process group");
                android.os.Process.killProcess(android.os.Process.myPid());
            })) publishPhase("error", "恢复时未能隔离旧会话。");
        } catch (Exception | LinkageError error) {
            Log.e("Codex", "Cannot retire dead native owner", error);
            publishPhase("error", "无法确认旧会话是否已停止。");
        }
    }
    private void cancelPendingLaunch() {
        if (pendingLaunch != null) mainHandler.removeCallbacks(pendingLaunch);
        pendingLaunch = null;
    }
    private void scheduleLaunch(long delay) {
        cancelPendingLaunch();
        if (destroyed || stopping || !recovery.permitsRecovery()) return;
        if (delay == 0) { launchWorkspace(); return; }
        publishPhase("recovering", "Codex 已中断，正在恢复会话…");
        pendingLaunch = () -> {
            pendingLaunch = null;
            if (destroyed || stopping || worker != null || !recovery.permitsRecovery()) return;
            long remaining = recovery.serviceRecreated(SystemClock.elapsedRealtime());
            if (!saveRecovery() || remaining < 0) {
                publishRecoveryExhausted();
                beginShutdown();
            } else scheduleLaunch(remaining);
        };
        mainHandler.postDelayed(pendingLaunch, delay);
    }
    private void publishRecoveryExhausted() {
        publishPhase("error", "Codex 未能在 90 秒内恢复，请重新打开应用。");
    }
    private void recoverWorkspace(String detail) {
        if (destroyed || stopping) return;
        if (connectorCallbacks.cancelPending()) connectorHandoffFailed();
        long delay = recovery.failed(SystemClock.elapsedRealtime());
        boolean persisted = saveRecovery();
        automaticRecovery = persisted && delay >= 0;
        restartWorkspace = automaticRecovery;
        restartDelay = automaticRecovery ? delay : 0;
        if (automaticRecovery) publishPhase("recovering", detail);
        else if (persisted) publishPhase("error", detail + "\n\nCodex 自动恢复已停止，请修复后重试。");
        // The retry cannot bypass either the native receipt or the actual Linux
        // wait. A surviving/quarantined owner therefore remains an explicit error.
        beginShutdown();
        if (automaticRecovery) applyShutdownAction(shutdownGate.requestRestart());
        synchronized (lifecycleLock) {
            if (linux != null) linux.destroy();
            if (worker != null) worker.interrupt();
        }
    }
    private PendingIntent openIntent(String thread) {
        Intent intent = new Intent(this, CodexActivity.class).addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP);
        if (thread != null) intent.setData(android.net.Uri.parse("codex://conversation/" + thread)).putExtra(EXTRA_THREAD, thread);
        return PendingIntent.getActivity(this, 0, intent, PendingIntent.FLAG_IMMUTABLE | PendingIntent.FLAG_UPDATE_CURRENT);
    }
    private Notification runtimeNotification() {
        String text = "starting".equals(phase) ? "正在启动 Codex…" :
            "recovering".equals(phase) ? "正在恢复 Codex…" :
            "stopping".equals(phase) ? "正在关闭 Codex…" :
            "error".equals(phase) ? "Codex 启动失败" :
            activeResponses == 1 ? "有一个对话正在进行" : activeResponses > 1 ? activeResponses + " 个对话正在进行" : "Codex 正在运行";
        boolean working = "ready".equals(phase) && activeResponses > 0;
        if (working && !responseStatus.isEmpty()) {
            List<String> lines = new ArrayList<>(responseStatus.values());
            text = lines.get((int) ((liveFrame / 12) % lines.size()));
            if (activeResponses > 1) text = activeResponses + " 个任务 · " + text;
        }
        PendingIntent stop = PendingIntent.getService(this, 1, new Intent(this, CodexRuntimeService.class).setAction(ACTION_STOP), PendingIntent.FLAG_IMMUTABLE);
        Notification.Builder builder = new Notification.Builder(this, "workspace").setSmallIcon(com.ai.codex.R.drawable.codex_notification_icon)
            .setContentTitle("Codex").setContentText(text).setContentIntent(openIntent(null))
            .setVisibility(Notification.VISIBILITY_PRIVATE).setOnlyAlertOnce(true).setShowWhen(false)
            .addAction(new Notification.Action.Builder(null, "安全退出", stop).build()).setOngoing(true);
        builder.setPublicVersion(new Notification.Builder(this, "workspace")
            .setSmallIcon(com.ai.codex.R.drawable.codex_notification_icon).setContentTitle("Codex")
            .setContentText(working ? "Codex 正在工作" : "Codex 正在运行").build());
        String nextLiveText = working ? text : "";
        if (!nextLiveText.equals(liveText)) { liveText = nextLiveText; liveTextSince = liveFrame; }
        return LiveNotifications.apply(this, builder, working && !LiveNotifications.phoneIsActive(this), text, liveFrame - liveTextSince).build();
    }
    private void broadcastPhase() {
        sendBroadcast(new Intent(ACTION_STATUS).setPackage(getPackageName()).putExtra("phase", phase)
                .putExtra("pickerSession", sessionToken)
                .putExtra("detail", phaseDetail).putExtra(EXTRA_PHASE_TIME, phaseAt)
                .putExtra(EXTRA_STARTUP_LOG, startupLog.snapshot()));
    }
    private void publishPhase(String next, String detail) {
        if (Looper.myLooper() != Looper.getMainLooper()) { mainHandler.post(() -> publishPhase(next, detail)); return; }
        if (destroyed) return;
        phase = next; phaseDetail = detail == null ? "" : detail;
        if (!phaseDetail.isEmpty()) startupLog.step(phaseDetail, SystemClock.elapsedRealtime());
        if ("ready".equals(next)) startupLog.step("Codex 桌面已就绪", SystemClock.elapsedRealtime());
        phaseAt = "stopping".equals(next) && shutdownRequestedAt != 0
                ? shutdownRequestedAt : SystemClock.elapsedRealtimeNanos();
        getSystemService(NotificationManager.class).notify(1, runtimeNotification());
        broadcastPhase();
        if ("ready".equals(next)) {
            // A successful start retires the previous failure report so the
            // diagnostic file always describes the current installation.
            try { java.nio.file.Files.deleteIfExists(
                    new File(getFilesDir(), "last-startup-error.txt").toPath()); } catch (Exception ignored) { }
            recovery.ready(SystemClock.elapsedRealtime());
            if (!saveRecovery()) { beginShutdown(); return; }
            automaticRecovery = false;
            String token = sessionToken;
            mainHandler.postDelayed(() -> {
                if (!destroyed && !stopping && sessionToken.equals(token)
                        && recovery.stable(SystemClock.elapsedRealtime())) saveRecovery();
            }, RuntimeRecoveryPolicy.STABLE_WINDOW_MS);
            openPendingConversation(); openPendingConnectorCallback();
        }
        if ("error".equals(next) && connectorCallbacks.cancelPending()) connectorHandoffFailed();
    }
    private void responseChanged(String thread, String title, ConversationActivity.Change change, int active, String status) {
        activeResponses = active;
        if (change == ConversationActivity.Change.STARTED || change == ConversationActivity.Change.UPDATED)
            responseStatus.put(thread, status + " · " + title);
        else responseStatus.remove(thread);
        mainHandler.removeCallbacks(scrollLiveStatus);
        if (active > 0) mainHandler.postDelayed(scrollLiveStatus, LiveNotifications.SCROLL_MS);
        NotificationManager manager = getSystemService(NotificationManager.class);
        manager.notify(1, runtimeNotification());
        if (change == ConversationActivity.Change.STARTED) { manager.cancel(thread, 2); return; }
        if (change == ConversationActivity.Change.UPDATED) return;
        Notification publicVersion = new Notification.Builder(this, "codex.conversations.v1")
            .setSmallIcon(com.ai.codex.R.drawable.codex_notification_icon).setContentTitle("Codex").setContentText("有一个对话已更新").build();
        manager.notify(thread, 2, new Notification.Builder(this, "codex.conversations.v1")
            .setSmallIcon(com.ai.codex.R.drawable.codex_notification_icon).setContentTitle(title)
            .setContentText(change == ConversationActivity.Change.COMPLETED ? "回复已完成" : "回复已中断")
            .setContentIntent(openIntent(thread)).setAutoCancel(true).setVisibility(Notification.VISIBILITY_PRIVATE)
            .setPublicVersion(publicVersion).setCategory(Notification.CATEGORY_STATUS).build());
    }
    private void openPendingConversation() {
        if (!"ready".equals(phase) || stopping || destroyed || pendingThread == null
                || conversationCommand == null || conversationEnvironment == null || activations == null) return;
        String thread = pendingThread; pendingThread = null;
        List<String> args = new ArrayList<>(conversationCommand);
        args.add("/usr/bin/chatgpt"); args.add("codex://threads/" + thread);
        Map<String, String> environment = new HashMap<>(conversationEnvironment);
        activations.launch("Codex-open-conversation", () -> {
                ProcessBuilder command = new ProcessBuilder(args);
                command.environment().putAll(environment);
                command.redirectOutput(new File("/dev/null")).redirectError(new File("/dev/null"));
                return command.start();
            }, (delivered, error) -> {
                if (!delivered && !(error instanceof InterruptedException))
                    Log.e("Codex", "Could not open the notified conversation", error);
            });
    }
    private void connectorHandoffFailed() {
        // A transport failure does not say anything about OAuth authorization.
        // Never log exceptions here: subprocess/Intent diagnostics may carry the URI.
        Log.e("Codex-Connector", "Connector callback handoff failed; reconnect from the client");
        android.widget.Toast.makeText(this, "登录回调未能传递，请在 Codex 中重新登录。", android.widget.Toast.LENGTH_LONG).show();
    }
    private void openPendingConnectorCallback() {
        String callback = connectorCallbacks.take("ready".equals(phase) && !stopping
                && !destroyed && conversationCommand != null && conversationEnvironment != null && activations != null);
        if (callback == null) return;
        List<String> args = new ArrayList<>(conversationCommand);
        // Fixed executable and one strictly validated URI argument, never a shell
        // command, option, project path, or generic codex deep-link dispatcher.
        args.add("/usr/bin/chatgpt"); args.add(callback);
        Map<String, String> environment = new HashMap<>(conversationEnvironment);
        boolean launched = activations.launch("Codex-connector-callback", () -> {
                ProcessBuilder command = new ProcessBuilder(args);
                command.environment().putAll(environment);
                command.redirectOutput(new File("/dev/null")).redirectError(new File("/dev/null"));
                return command.start();
            }, (delivered, error) -> {
                // No automatic retry or exception logging: the invocation may
                // already have submitted this one-time callback to the client.
                connectorCallbacks.completed();
                mainHandler.post(() -> {
                    if (delivered) Log.i("Codex-Connector", "Connector callback invocation completed; authorization result belongs to the client");
                    else if (!destroyed) connectorHandoffFailed();
                });
            });
        if (!launched) {
            connectorCallbacks.completed();
            connectorHandoffFailed();
        }
    }
    private void interruptActivations() {
        synchronized (lifecycleLock) { if (activations != null) activations.cancel(); }
    }
    private void startObservers(File root, String guestHome, File temporary, String token,
            java.util.concurrent.CompletableFuture<Void> clientReady) throws Exception {
        CodexConversationMonitor monitor = new CodexConversationMonitor(new File(root, guestHome.substring(1) + "/.codex"),
            (thread, title, change, active, status) -> mainHandler.post(() -> {
                if (!destroyed && !stopping && sessionToken.equals(token)) responseChanged(thread, title, change, active, status);
            }));
        conversations = monitor;
        monitor.start().get(10, java.util.concurrent.TimeUnit.SECONDS);
        File ready = new File(temporary, "codex-client-ready");
        FileObserver observer = new FileObserver(temporary, FileObserver.CLOSE_WRITE | FileObserver.MOVED_TO) {
            @Override public void onEvent(int event, String path) {
                if (!"codex-client-ready".equals(path)) return;
                try {
                    String value = java.nio.file.Files.readString(ready.toPath()).trim();
                    if (token.equals(value)) {
                        clientReady.complete(null);
                        mainHandler.post(() -> {
                            if (!destroyed && !stopping && sessionToken.equals(token)) publishPhase("ready", "");
                        });
                    }
                } catch (IOException error) { Log.w("Codex", "Readiness event unavailable", error); }
            }
        };
        readyObserver = observer; observer.startWatching();
    }
    private void stopObservers() {
        FileObserver ready = readyObserver; readyObserver = null;
        CodexConversationMonitor monitor = conversations; conversations = null;
        if (ready != null) ready.stopWatching();
        if (monitor != null) monitor.close();
    }
    private void prepareNative(CodexExecutorRuntime runtime) {
        runtime.prepare().whenComplete((endpoint, error) -> mainHandler.post(() -> {
            if (destroyed || runtime != executorRuntime) return;
            if (error != null) {
                Log.e("Codex", "Selected native executor is unavailable", error);
                if (worker == null && !stopping) beginShutdown();
            } else {
                Log.i("Codex", "Authenticated native executor endpoint prepared; desktop launcher unchanged");
            }
        }));
    }
    private void launchWorkspace() {
        if (destroyed || stopping || worker != null || !recovery.permitsRecovery()) return;
        recovery.launching();
        if (!saveRecovery()) { beginShutdown(); return; }
        activeResponses = 0;
        responseStatus.clear();
        mainHandler.removeCallbacks(scrollLiveStatus);
        liveFrame = 0;
        conversationCommand = null;
        conversationEnvironment = null;
        startupLog.reset(SystemClock.elapsedRealtime());
        publishPhase("starting", "正在检查本地运行环境…");
        synchronized (lifecycleLock) {
            if (destroyed || worker != null) return;
            stopping = false;
            restartWorkspace = false;
            CodexExecutorRuntime runtime = executorRuntime;
            // Both the group and native owner identify this workspace generation.
            RuntimeActivations generationActivations = new RuntimeActivations(lifecycleLock,
                    () -> runtime == executorRuntime && !destroyed && !stopping && linux != null && linux.isAlive());
            activations = generationActivations;
            workspaceClosed = new java.util.concurrent.CompletableFuture<>();
            java.util.concurrent.CompletableFuture<Void> completion = workspaceClosed;
            worker = new Thread(() -> startWorkspace(runtime, completion, generationActivations), "Codex-runtime");
            worker.start();
        }
    }
    private void requestStop() {
        // Commit the user's authority before any callback can schedule a retry.
        recovery.userStopped();
        saveRecovery();
        cancelPendingLaunch();
        automaticRecovery = false;
        if (finishingShutdown) pendingShutdownAction = RuntimeShutdownGate.Action.STOP_SERVICE;
        restartDelay = 0;
        shutdownRequestedAt = SystemClock.elapsedRealtimeNanos();
        phaseAt = shutdownRequestedAt;
        if ("error".equals(phase)) broadcastPhase();
        if (connectorCallbacks.cancelPending()) connectorHandoffFailed();
        java.lang.Process running;
        Thread startingThread;
        RuntimeShutdownGate.Action completed;
        synchronized (lifecycleLock) {
            restartWorkspace = false;
            completed = shutdownGate.cancelRestart();
            running = linux;
            startingThread = worker;
        }
        beginShutdown();
        if (running != null) running.destroy();
        if (startingThread != null) startingThread.interrupt();
        applyShutdownAction(completed);
    }
    /** Main-thread transition: retain foreground status throughout native cleanup. */
    private void beginShutdown() {
        if (shutdownRequestedAt == 0) shutdownRequestedAt = SystemClock.elapsedRealtimeNanos();
        if (!"error".equals(phase) && !automaticRecovery) publishPhase("stopping", "");
        synchronized (lifecycleLock) {
            if (destroyed || stopping) return;
            stopping = true;
            shutdownComplete = false;
            shutdownGeneration = shutdownGate.begin(worker != null);
        }
        interruptActivations();
        long generation = shutdownGeneration;
        CodexExecutorRuntime runtime = executorRuntime;
        try {
            runtime.requestStop().whenComplete((ignored, error) -> mainHandler.post(() -> {
                if (destroyed || runtime != executorRuntime) return;
                if (error != null) {
                    Log.e("Codex", "Native cleanup is unconfirmed; retaining runtime service", error);
                    publishPhase("error", "尚未确认旧会话已停止，正在等待其进程退出后恢复。");
                }
                applyShutdownAction(shutdownGate.nativeCompleted(generation, error));
            }));
        } catch (RuntimeException | LinkageError error) {
            Log.e("Codex", "Native stop request failed; retaining runtime service", error);
            applyShutdownAction(shutdownGate.nativeCompleted(generation, error));
        }
    }
    private void applyShutdownAction(RuntimeShutdownGate.Action action) {
        if (destroyed || action == RuntimeShutdownGate.Action.WAIT) return;
        pendingShutdownAction = action;
        if (finishingShutdown) return;
        finishingShutdown = true;
        long generation = shutdownGeneration;
        // Directory cleanup can involve tens of thousands of files. Keep it
        // off the UI thread, after BOTH lifetime gates, with no new launcher.
        new Thread(() -> {
            boolean reaped = reapOwnedProcesses();
            if (reaped) {
                try {
                    SessionTemporaryFiles.Result result = SessionTemporaryFiles.clearAfterExit(getCacheDir().toPath());
                    Log.i("Codex", "Session temporary cleanup: entries=" + result.entries()
                            + " bytes=" + result.bytes() + " failures=" + result.failures());
                    recordTemporaryCleanup(result);
                } catch (IOException error) { Log.w("Codex", "Session temporary cleanup incomplete", error); }
            }
            mainHandler.post(() -> {
                if (destroyed || generation != shutdownGeneration) return;
                finishingShutdown = false;
                if (!reaped) {
                    publishPhase("error", "仍有后台进程未退出，暂不清理临时文件。");
                    mainHandler.postDelayed(() -> {
                        // A delayed recheck must never reap a newer launch.
                        if (!destroyed && stopping && !shutdownComplete && generation == shutdownGeneration)
                            applyShutdownAction(pendingShutdownAction);
                    }, 1000);
                    return;
                }
                finishShutdown(pendingShutdownAction);
            });
        }, "Codex-session-cleanup").start();
    }
    private void recordTemporaryCleanup(SessionTemporaryFiles.Result result) {
        android.util.AtomicFile report = new android.util.AtomicFile(new File(getFilesDir(), "session-cleanup-status.json"));
        FileOutputStream output = null;
        try {
            byte[] bytes = (new org.json.JSONObject().put("completedAt", System.currentTimeMillis())
                    .put("entries", result.entries()).put("bytes", result.bytes())
                    .put("failures", result.failures()).toString(2) + "\n")
                    .getBytes(java.nio.charset.StandardCharsets.UTF_8);
            output = report.startWrite();
            output.write(bytes);
            report.finishWrite(output);
        } catch (Exception error) {
            if (output != null) report.failWrite(output);
            Log.w("Codex", "Could not retain temporary cleanup summary", error);
        }
    }
    private void finishShutdown(RuntimeShutdownGate.Action action) {
        if (action == RuntimeShutdownGate.Action.RESTART) {
            // requestStop permanently closes one native owner. A restart needs
            // a fresh registered owner, only after the old one is really clean.
            boolean launch = restartWorkspace;
            long delay = restartDelay;
            executorRuntime = newExecutorRuntime();
            stopping = false;
            shutdownComplete = false;
            shutdownRequestedAt = 0;
            restartWorkspace = false;
            restartDelay = 0;
            if (launch) {
                if (delay > 0) delay = recovery.serviceRecreated(SystemClock.elapsedRealtime());
                if (delay < 0) { saveRecovery(); publishRecoveryExhausted(); beginShutdown(); }
                else scheduleLaunch(delay);
            }
            else {
                prepareNative(executorRuntime);
            }
        } else if (action == RuntimeShutdownGate.Action.STOP_SERVICE) {
            shutdownComplete = true;
            stopSelfResult(latestStartId);
        }
    }

    /**
     * PRoot and Electron intentionally create helpers which can outlive their
     * direct parent (PPID becomes 1). Waiting on the top-level Process is
     * therefore insufficient: those helpers keep the application UID in the
     * phantom-process budget and can make Android trim a later session. Once
     * both native cleanup and the workspace wait have completed, every process
     * of this UID except the two Java application processes belongs to the
     * current Codex session and can be terminated before a restart/stop.
     */
    private ArrayList<Integer> ownedSessionProcesses() {
        final int uid = android.os.Process.myUid();
        final int self = android.os.Process.myPid();
        ArrayList<Integer> candidates = new ArrayList<>();
        File proc = new File("/proc");
        File[] entries = proc.listFiles();
        if (entries == null) return null;
        for (File entry : entries) {
            String name = entry.getName();
            if (!name.matches("[0-9]+")) continue;
            int pid;
            try { pid = Integer.parseInt(name); }
            catch (NumberFormatException ignored) { continue; }
            if (pid == self) continue;
            if (processUid(entry) != uid) continue;
            String command = readProcessCommand(entry);
            if (command == null) return null; // Cannot prove a helper is gone.
            // Only this installation's own helpers are excluded; a prefix match
            // would also exclude a co-installed build with a longer id and leak
            // its processes instead of reaping them.
            String selfPackage=getPackageName();
            if (!command.equals(selfPackage) && !command.startsWith(selfPackage + "/")
                    && !command.startsWith(selfPackage + ":")) candidates.add(pid);
        }
        return candidates;
    }
    private boolean reapOwnedProcesses() {
        final int uid = android.os.Process.myUid();
        for (int attempt = 0; attempt < 3; attempt++) {
            ArrayList<Integer> candidates = ownedSessionProcesses();
            if (candidates == null) return false;
            if (candidates.isEmpty()) return true;
            for (int pid : candidates) {
                try {
                    if (processUid(new File("/proc", Integer.toString(pid))) == uid) Os.kill(pid, OsConstants.SIGTERM);
                } catch (ErrnoException ignored) { }
            }
            SystemClock.sleep(150);
            for (int pid : candidates) {
                try {
                    if (processUid(new File("/proc", Integer.toString(pid))) == uid) Os.kill(pid, OsConstants.SIGKILL);
                } catch (ErrnoException ignored) { }
            }
            SystemClock.sleep(150);
        }
        ArrayList<Integer> remaining = ownedSessionProcesses();
        return remaining != null && remaining.isEmpty();
    }

    private static String readProcessCommand(File entry) {
        try {
            byte[] bytes = java.nio.file.Files.readAllBytes(new File(entry, "cmdline").toPath());
            if (bytes.length == 0) return "";
            for (int i = 0; i < bytes.length; ++i) if (bytes[i] == 0) bytes[i] = ' ';
            return new String(bytes, java.nio.charset.StandardCharsets.UTF_8).trim();
        } catch (Exception ignored) { return null; }
    }

    private static int processUid(File entry) {
        try {
            for (String line : java.nio.file.Files.readAllLines(new File(entry, "status").toPath())) {
                if (line.startsWith("State:") && line.contains("Z")) return -1;
                if (!line.startsWith("Uid:")) continue;
                String[] parts = line.trim().split("\\s+");
                return Integer.parseInt(parts[1]);
            }
        } catch (Exception ignored) { }
        return -1;
    }
    private void startupStep(CodexExecutorRuntime runtime, String message) {
        mainHandler.post(() -> {
            if (!destroyed && !stopping && runtime == executorRuntime
                    && "starting".equals(phase) && startupLog.step(message, SystemClock.elapsedRealtime())) broadcastPhase();
        });
    }
    private void startWorkspace(CodexExecutorRuntime runtime, java.util.concurrent.CompletableFuture<Void> completion,
            RuntimeActivations generationActivations) {
        java.lang.Process started = null;
        byte[] keyringPassword = null;
        com.ai.codex.CodexNetworkProxy activeProxy = null;
        String failureDetail = "Codex 已中断。";
        boolean normalClientExit = false;
        try {
            com.ai.codex.install.PhoneRuntimeInstaller.ensureInstalled(this, detail -> publishPhase("starting", detail));
            File root = new File(getFilesDir(), "debian");
            com.ai.codex.install.EmbeddedRuntimePayloadInstaller.install(this, root,
                    detail -> publishPhase("starting", detail));
            GuestIdentity identity = GuestIdentity.load(root.toPath());
            requireReadableFile(root, "usr/bin/env");
            requireReadableFile(root, "usr/local/bin/codex-session");
            requireReadableFile(root, "usr/local/lib/codex/codex_keyring.py");
            requireReadableFile(root, "usr/local/lib/codex/codex_ime.py");
            requireReadableFile(root, "usr/local/lib/codex/keyboard-focus.js");
            requireReadableFile(root, "usr/share/X11/xkb/rules/evdev");
            startupStep(runtime, "Linux 运行环境已就绪");
            startupStep(runtime, "正在准备本地执行服务…");
            CodexExecutorRuntime.Endpoint nativeEndpoint = runtime.isNativeSelected()
                    ? runtime.prepare(identity.home).get(90, java.util.concurrent.TimeUnit.SECONDS) : null;
            startupStep(runtime, "本地执行服务已就绪");
            File localTools = nativeEndpoint != null && nativeEndpoint.directNative()
                    ? CodexLocalTools.install(this, identity, new File(nativeEndpoint.workspace())) : null;
            String desktop = localTools == null ? null : com.ai.codex.install.DesktopClientInstaller.install(
                    this, root, () -> publishPhase("starting", "正在安装新版 Codex 桌面端…"));
            startupStep(runtime, "Codex 桌面资源已就绪");
            if (nativeEndpoint != null && nativeEndpoint.directNative()) {
                requireReadableFile(root, "usr/local/bin/codex-native");
                requireReadableFile(root, "usr/local/libexec/codex/codex-native");
            }
            // Validate Linux and unlock its existing credential before creating native
            // X11 threads. A missing first-install component must not leave a partial
            // display server running or request a Linux password window.
            keyringPassword = KeyringVault.loadPassword(this);
            synchronized (lifecycleLock) {
                if (stopping || destroyed) throw new InterruptedException("Workspace stopped");
            }
            File temp = new File(getCacheDir(), "x11"); temp.mkdirs();
            String token = UUID.randomUUID().toString();
            sessionToken = token;
            java.util.concurrent.CompletableFuture<Void> clientReady = new java.util.concurrent.CompletableFuture<>();
            startObservers(root, identity.home, temp, token, clientReady);
            File sharedMemory = new File(getCacheDir(), "shm");
            if (!sharedMemory.isDirectory() && !sharedMemory.mkdirs()) throw new IOException("Cannot create shared memory directory");
            Os.setenv("TMPDIR", temp.getAbsolutePath(), true);
            Os.setenv("XKB_CONFIG_ROOT", new File(root, "usr/share/X11/xkb").getAbsolutePath(), true);
            System.loadLibrary("Xlorie");
            java.util.concurrent.CompletableFuture<Void> xStarted = new java.util.concurrent.CompletableFuture<>();
            mainHandler.post(() -> {
                try {
                    if (stopping || destroyed) throw new InterruptedException("Workspace stopped");
                    if (!xReady) {
                        CmdEntryPoint.ctx = this;
                        new CmdEntryPoint(new String[]{":2", "-nolisten", "tcp"});
                        xReady = true;
                    }
                    xStarted.complete(null);
                } catch (Throwable error) { xStarted.completeExceptionally(error); }
            });
            xStarted.get(15, java.util.concurrent.TimeUnit.SECONDS);
            startupStep(runtime, "X11 显示服务已就绪");
            File aliases = new File(getFilesDir(), "native"); aliases.mkdirs();
            File alias = new File(aliases, "libtalloc.so.2");
            refreshLibraryAlias(alias, getApplicationInfo().nativeLibraryDir + "/libtalloc.so");
            List<String> args = new ArrayList<>(Arrays.asList(
                getApplicationInfo().nativeLibraryDir + "/libproot.so", "--kill-on-exit", "--link2symlink", "--sysvipc",
                "-r", root.getAbsolutePath(), "-i", identity.prootIds(), "-w",
                nativeEndpoint != null && nativeEndpoint.directNative() ? nativeEndpoint.workspace() : identity.home,
                "-b", "/dev", "-b", "/proc", "-b", "/sys", "-b", "/system", "-b", "/apex",
                "-b", temp.getAbsolutePath() + ":/tmp",
                "-b", sharedMemory.getAbsolutePath() + ":/dev/shm"));
            if (android.os.Environment.isExternalStorageManager()) {
                args.add("-b"); args.add("/storage");
                args.add("-b"); args.add(android.os.Environment.getExternalStorageDirectory().getPath() + ":/sdcard");
            }
            if (nativeEndpoint != null && nativeEndpoint.directNative()) {
                // The controller and native authority must observe identical
                // absolute paths and inodes. Bind only the declared roots.
                for (String shared : new String[] {nativeEndpoint.workspace(), nativeEndpoint.endpointRoot(),
                        nativeEndpoint.pythonRoot(), nativeEndpoint.nativeRoot()}) {
                    args.add("-b"); args.add(shared + ":" + shared);
                }
                args.add("-b"); args.add(localTools.getPath() + ":" + localTools.getPath());
            }
            args.addAll(Arrays.asList("/usr/bin/env", "-i", "HOME=" + identity.home, "USER=" + identity.user, "LOGNAME=" + identity.user,
                "LANG=C.UTF-8", "TZ=" + java.util.TimeZone.getDefault().getID(),
                "PATH=/usr/local/bin:/usr/bin:/bin" + (localTools == null ? "" : ":" + new File(localTools, "bin").getPath()),
                "DISPLAY=:2", "CODEX_IME_UID=" + android.os.Process.myUid(),
                "CODEX_URL_UID=" + android.os.Process.myUid(),
                "CODEX_SCALE=" + (getResources().getInteger(com.ai.codex.R.integer.codex_desktop_scale_percent) / 100f),
                "CODEX_GRAPHICS_MODE=" + com.ai.codex.CodexGraphics.mode(this),
                "CODEX_LAZY_MCP=1",
                "CODEX_THREAD_UNLOAD_SECS=180"));
            args.add("CODEX_SESSION_TOKEN=" + token);
            if (!getResources().getBoolean(com.ai.codex.R.bool.codex_require_inner_display))
                args.add("CODEX_PHONE_CLIENT_COMPAT=1");
            if (localTools != null) args.add("CODEX_TOOLS_DIR=" + localTools.getPath());
            if (desktop != null) args.add("CODEX_PHONE_DESKTOP_DIR=" + desktop);
            if (nativeEndpoint != null && nativeEndpoint.directNative()) {
                args.add("CODEX_CLI_PATH=/usr/local/bin/codex-native");
                args.add("CODEX_NATIVE_BOOTSTRAP=" + nativeEndpoint.startupManifest());
                args.add("CODEX_NATIVE_WORKSPACE=" + nativeEndpoint.workspace());
            }
            args.addAll(Arrays.asList("/bin/bash", "/usr/local/bin/codex-session"));
            ProcessBuilder builder = new ProcessBuilder(args);
            builder.environment().put("LD_LIBRARY_PATH", aliases + ":" + getApplicationInfo().nativeLibraryDir);
            builder.environment().put("PROOT_LOADER", getApplicationInfo().nativeLibraryDir + "/libproot-loader.so");
            builder.environment().put("PROOT_LOADER_32", getApplicationInfo().nativeLibraryDir + "/libproot-loader32.so");
            builder.environment().put("PROOT_TMP_DIR", temp.getAbsolutePath());
            // Os.setenv above configures Xlorie in this process. Give the child
            // an explicit private directory too; ProcessBuilder owns its env map.
            builder.environment().put("TMPDIR", temp.getAbsolutePath());
            // PRoot cannot run inside this application's untrusted_app domain: both
            // its accelerated and its compatible modes die with SIGSEGV here
            // (measured: vpid 1: terminated with signal 11 for each), because that
            // domain forbids the ptrace a tracer needs. Real chroot needs no ptrace
            // and is entered through the same su channel the root feature already
            // uses, so prefer it and keep PRoot as the fallback without root.
            boolean useChroot = com.ai.codex.CodexChrootChannel.isAvailable(this);
            android.util.Log.i("CodexChroot", "desktop session backend="
                    + (useChroot ? "chroot" : "proot"));
            if (!useChroot) {
                com.ai.codex.install.ProotEnvironment.Selection prootMode =
                        com.ai.codex.install.ProotEnvironment.prepare(
                                builder, getFilesDir().toPath(), android.os.Build.FINGERPRINT);
                android.util.Log.i("Codex", "PRoot seccomp: " + prootMode);
            }
            List<String> openArgs = new ArrayList<>(args.subList(0, args.size() - 2));
            Map<String, String> openEnvironment = new HashMap<>(builder.environment());
            mainHandler.post(() -> { conversationCommand = openArgs; conversationEnvironment = openEnvironment; });
            File runtimeLog = new File(getFilesDir(), "runtime.log");
            builder.redirectErrorStream(true).redirectOutput(runtimeLog);
            startupStep(runtime, "正在启动 Codex 桌面进程…");
            synchronized (lifecycleLock) {
                if (stopping || destroyed) throw new InterruptedException("Workspace stopped");
                if (useChroot) {
                    // Only the guest-visible variables the PRoot argument list
                    // declared are forwarded. Copying the whole ProcessBuilder
                    // environment would leak Android-internal entries such as
                    // ANDROID_SOCKET_zygote, which the launcher rejects.
                    List<String> guestEnv = new ArrayList<>();
                    for (String argument : args) {
                        if (argument.indexOf('=') <= 0) continue;
                        String name = argument.substring(0, argument.indexOf('='));
                        if (!name.matches("[A-Za-z_][A-Za-z0-9_]*")) continue;
                        if (name.equals("HOME") || name.equals("USER") || name.equals("LOGNAME")
                                || name.equals("PATH") || name.equals("LANG")
                                || name.equals("PROOT_LOADER") || name.equals("PROOT_LOADER_32")
                                || name.equals("PROOT_TMP_DIR") || name.equals("LD_LIBRARY_PATH")
                                || name.equals("TMPDIR")) continue;
                        guestEnv.add(argument);
                    }
                    // The guest UID cannot connect directly under untrusted_app.
                    // Bind a one-launch authenticated CONNECT endpoint in this
                    // app process, where INTERNET is already granted.
                    activeProxy = com.ai.codex.CodexNetworkProxy.start();
                    activeProxy.publishStatusTo(new java.io.File(getFilesDir(), "network-proxy-status.json"));
                    guestEnv.add("CODEX_NETWORK_PROXY=" + activeProxy.proxyUrl());
                    guestEnv.add("CODEX_NETWORK_PROXY_TOKEN=" + activeProxy.token());
                    publishToolProxy(activeProxy.proxyUrl());
                    // Mark the real-chroot backend explicitly. The guest uses this
                    // only to avoid PRoot-specific Chromium workarounds and the
                    // PRoot-only automatic software-rendering downgrade.
                    guestEnv.add("CODEX_CHROOT=1");
                    // Host paths the session reaches. The X11 socket directory is
                    // bound at the guest's own /tmp, exactly as -b temp:/tmp does
                    // on the PRoot path, or DISPLAY=:2 connects to nothing.
                    List<java.io.File> binds = new ArrayList<>();
                    for (java.io.File bind : new java.io.File[] {sharedMemory, aliases,
                            new java.io.File(getApplicationInfo().nativeLibraryDir)}) {
                        if (bind != null && bind.exists()) binds.add(bind);
                    }
                    if (nativeEndpoint != null && nativeEndpoint.directNative()) {
                        for (String shared : new String[] {nativeEndpoint.workspace(),
                                nativeEndpoint.endpointRoot(), nativeEndpoint.pythonRoot(),
                                nativeEndpoint.nativeRoot()}) binds.add(new java.io.File(shared));
                    }
                    if (localTools != null) binds.add(localTools);
                    if (desktop != null) binds.add(new java.io.File(desktop));

                    // Match the PRoot launch contract for display policy, shared
                    // storage, app files and the native file picker.
                    java.io.File displayLayout = com.ai.codex.CodexFoldableLayout.initialize(this);
                    guestEnv.add("CODEX_DISPLAY_STATE=/run/codex-display/layout.json");
                    guestEnv.add("CODEX_PICKER_DIR=/tmp/picker-" + token);
                    java.io.File pickerDir = new java.io.File(temp, "picker-" + token);
                    if (!pickerDir.isDirectory() && !pickerDir.mkdirs())
                        throw new IOException("Cannot create picker exchange directory");
                    java.util.List<String> pickerRoots = new java.util.ArrayList<>();
                    String workspaceRoot = nativeEndpoint != null && nativeEndpoint.directNative()
                            ? nativeEndpoint.workspace() : identity.home;
                    pickerRoots.add(workspaceRoot);
                    pickerRoots.add(new java.io.File(getFilesDir(), "projects").getCanonicalPath());
                    boolean allFiles = android.os.Environment.isExternalStorageManager();
                    String externalRoot = android.os.Environment.getExternalStorageDirectory().getCanonicalPath();
                    if (allFiles) {
                        pickerRoots.add(externalRoot);
                        guestEnv.add("CODEX_TERMUX_SHARED_STORAGE=" + externalRoot);
                    }
                    org.json.JSONArray pickerArray = new org.json.JSONArray();
                    java.util.LinkedHashSet<String> pickerUnique = new java.util.LinkedHashSet<>();
                    for (String rootPath : pickerRoots) {
                        java.io.File candidate = new java.io.File(rootPath);
                        if (candidate.isDirectory()) pickerUnique.add(candidate.getCanonicalPath());
                    }
                    for (String rootPath : pickerUnique) pickerArray.put(rootPath);
                    guestEnv.add("CODEX_PICKER_ROOTS=" + pickerArray.toString());

                    List<String> mapped = new ArrayList<>();
                    java.util.LinkedHashSet<String> mappedUnique = new java.util.LinkedHashSet<>();
                    mappedUnique.add(temp.getAbsolutePath() + ":/tmp");
                    mappedUnique.add(displayLayout.getAbsolutePath() + ":/run/codex-display");
                    // Preserve /data/data and /data/user/0 aliases for shared files, matching PRoot.
                    java.io.File filesCanonical = getFilesDir().getCanonicalFile();
                    mappedUnique.add(getFilesDir().getAbsolutePath() + ":" + getFilesDir().getAbsolutePath());
                    mappedUnique.add(filesCanonical.getAbsolutePath() + ":" + filesCanonical.getAbsolutePath());
                    java.io.File legacyFiles = new java.io.File("/data/data/" + getPackageName(), "files");
                    if (legacyFiles.getCanonicalFile().equals(filesCanonical))
                        mappedUnique.add(legacyFiles.getAbsolutePath() + ":" + legacyFiles.getAbsolutePath());
                    if (allFiles) {
                        mappedUnique.add("/storage:/storage");
                        mappedUnique.add(externalRoot + ":/sdcard");
                    }
                    mapped.addAll(mappedUnique);
                    List<String> guest = new ArrayList<>(List.of("/bin/bash", "/usr/local/bin/codex-session"));
                    // A desktop session is long-lived; the launcher still needs a
                    // finite bound, so allow a day and let stop() end it earlier.
                    started = com.ai.codex.CodexChrootChannel.start(this, root, identity.uid,
                            identity.home, 24L * 60 * 60, guestEnv, binds, mapped, guest, runtimeLog);
                } else {
                    started = builder.start();
                }
                linux = started;
                wakeLock = getSystemService(PowerManager.class).newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "Codex:workspace");
                wakeLock.acquire();
                if (audioBridge != null) audioBridge.start();
            }
            try (OutputStream input = started.getOutputStream()) {
                input.write(keyringPassword);
            } finally {
                Arrays.fill(keyringPassword, (byte) 0);
                keyringPassword = null;
            }
            // Use the same bounded startup budget as native preparation. A live
            // client without a window must not leave an endless loading screen.
            // A first-run PRoot rootfs installation can legitimately run for
            // minutes, so the deadline is renewed while the runtime transcript
            // keeps making observable progress; a stall still fails after 90s,
            // and a 15-minute ceiling bounds even a healthy long installation.
            long windowDeadline = SystemClock.elapsedRealtime() + java.util.concurrent.TimeUnit.SECONDS.toMillis(300);
            long overallDeadline = SystemClock.elapsedRealtime() + java.util.concurrent.TimeUnit.MINUTES.toMillis(15);
            String lastTranscript = null;
            while (!clientReady.isDone()) {
                String transcript = com.ai.codex.CodexStartupLog.readTail(runtimeLog);
                if (transcript != null && !transcript.equals(lastTranscript)) {
                    lastTranscript = transcript;
                    windowDeadline = SystemClock.elapsedRealtime() + java.util.concurrent.TimeUnit.SECONDS.toMillis(300);
                }
                mainHandler.post(() -> {
                    if (!destroyed && !stopping && runtime == executorRuntime
                            && "starting".equals(phase) && startupLog.runtime(transcript)) broadcastPhase();
                });
                // FileObserver delivery is best-effort on vendor ROMs. Poll the
                // same bounded launch-token receipt before checking the deadline.
                File receipt = new File(temp, "codex-client-ready");
                try {
                    if (java.nio.file.Files.isRegularFile(receipt.toPath(), java.nio.file.LinkOption.NOFOLLOW_LINKS)
                            && receipt.length() <= 128 && token.equals(java.nio.file.Files.readString(receipt.toPath()).trim())) {
                        clientReady.complete(null);
                        mainHandler.post(() -> { if (!destroyed && !stopping && sessionToken.equals(token)) publishPhase("ready", ""); });
                    }
                } catch (IOException ignored) { }
                if (clientReady.isDone()) break;
                if (started.waitFor(1, java.util.concurrent.TimeUnit.SECONDS))
                    throw new IOException("Codex 在窗口打开前已退出（代码 " + started.exitValue() + ").");
                if (SystemClock.elapsedRealtime() >= windowDeadline)
                    throw new IOException("Codex 启动停滞超过 90 秒未打开窗口。请在 Android 工具中导出日志；也可选择兼容模式后重新启动。");
                if (SystemClock.elapsedRealtime() >= overallDeadline)
                    throw new IOException("Codex 首次安装超过 15 分钟仍未完成。请在 Android 工具中导出日志后重试。");
            }
            int exit = started.waitFor();
            Log.i("Codex", "Linux exited with " + exit);
            normalClientExit = RuntimeClientExit.isNormal(exit, clientReady.isDone(),
                    new File(temp, "codex-client-stopped").toPath(), token);
            failureDetail = "Codex 已退出（代码 " + exit + "），正在恢复会话…";
        } catch (InterruptedException e) {
            // Stop is expected; clear the flag while waiting for process cleanup below.
            Thread.interrupted();
        } catch (Exception | LinkageError e) {
            Log.e("Codex", "Workspace failed", e);
            failureDetail = e.toString();
            // Some vendor builds suppress application logcat messages. Keep
            // this bounded startup failure in private app storage as well.
            android.util.AtomicFile report = new android.util.AtomicFile(new File(getFilesDir(), "last-startup-error.txt"));
            FileOutputStream output = null;
            try {
                java.io.StringWriter text = new java.io.StringWriter();
                e.printStackTrace(new java.io.PrintWriter(text));
                byte[] bytes = text.toString().getBytes(java.nio.charset.StandardCharsets.UTF_8);
                output = report.startWrite();
                output.write(bytes, 0, Math.min(bytes.length, 65536));
                report.finishWrite(output);
            } catch (Exception ignored) { if (output != null) report.failWrite(output); }
        } finally {
            publishToolProxy(null);
            if (activeProxy != null) activeProxy.close();
            // Close this generation before waiting for Linux. Every transient
            // activation must also finish before workspaceClosed is published.
            generationActivations.cancel();
            if (audioBridge != null) audioBridge.stop();
            if (keyringPassword != null) Arrays.fill(keyringPassword, (byte) 0);
            stopLinux(started);
            generationActivations.closeAndJoin();
            stopObservers();
            synchronized (lifecycleLock) {
                if (linux == started) linux = null;
                if (activations == generationActivations) activations = null;
                if (wakeLock != null && wakeLock.isHeld()) wakeLock.release();
                wakeLock = null;
            }
            completion.complete(null);
            Thread finished = Thread.currentThread();
            String observedFailure = failureDetail;
            boolean userQuit = normalClientExit;
            mainHandler.post(() -> {
                if (worker != finished || destroyed) return;
                worker = null;
                if (stopping) applyShutdownAction(shutdownGate.workspaceExited(shutdownGeneration));
                else if (userQuit) requestStop();
                else recoverWorkspace(observedFailure);
            });
        }
    }
    private static void requireReadableFile(File root, String relative) throws IOException {
        File component = new File(root, relative);
        if (!component.isFile() || !component.canRead()) {
            throw new IOException("Linux 运行环境缺少必要组件：" + relative);
        }
    }
    private static void refreshLibraryAlias(File alias, String target) throws ErrnoException {
        try {
            if (target.equals(Os.readlink(alias.getAbsolutePath()))) return;
        } catch (ErrnoException e) {
            if (e.errno != OsConstants.ENOENT && e.errno != OsConstants.EINVAL) throw e;
        }
        // APK updates move nativeLibraryDir. readlink also sees a dangling old link.
        File replacement = new File(alias.getParentFile(), alias.getName() + ".new");
        try { Os.remove(replacement.getAbsolutePath()); }
        catch (ErrnoException e) { if (e.errno != OsConstants.ENOENT) throw e; }
        Os.symlink(target, replacement.getAbsolutePath());
        Os.rename(replacement.getAbsolutePath(), alias.getAbsolutePath());
    }
    private static void stopLinux(java.lang.Process running) {
        if (running == null || !running.isAlive()) return;
        boolean interrupted = false;
        running.destroy();
        try {
            if (!running.waitFor(2, java.util.concurrent.TimeUnit.SECONDS)) {
                running.destroyForcibly();
            }
        } catch (InterruptedException e) {
            running.destroyForcibly();
            interrupted = true;
        }
        // A deadline or interrupt is not a process-exit receipt. Keep the worker
        // and foreground service until the actual child has been waited for.
        for (;;) {
            try { running.waitFor(); break; }
            catch (InterruptedException e) { interrupted = true; running.destroyForcibly(); }
        }
        if (interrupted) Thread.currentThread().interrupt();
    }
    @Override public void onDestroy() {
        if (audioBridge != null) audioBridge.stop();
        cancelPendingLaunch();
        unregisterReceiver(statusQuery);
        unregisterReceiver(phoneLiveChanged);
        connectorCallbacks.cancelPending();
        interruptActivations();
        stopObservers();
        stopForeground(STOP_FOREGROUND_REMOVE);
        if (!"error".equals(phase)) {
            phase = "stopped";
            phaseAt = shutdownRequestedAt != 0 ? shutdownRequestedAt : SystemClock.elapsedRealtimeNanos();
            broadcastPhase();
        }
        synchronized (lifecycleLock) {
            destroyed = true;
            stopping = true;
            shutdownGate.destroy();
            if (linux != null) linux.destroy();
            if (worker != null) worker.interrupt();
            if (wakeLock != null && wakeLock.isHeld()) wakeLock.release();
            wakeLock = null;
        }
        super.onDestroy();
        // A system-initiated destruction can bypass our normal foreground gate.
        // Request cleanup immediately, then request process exit only after the
        // workspace worker has really waited for its child. Register the exit
        // through the native generation gate at that time, so this old Service
        // cannot kill an intervening new Service generation.
        CodexExecutorRuntime endingRuntime = executorRuntime;
        endingRuntime.requestStop();
        workspaceClosed.thenRun(() -> mainHandler.post(() -> endingRuntime.shutdownAfterCleanup(
                () -> android.os.Process.killProcess(android.os.Process.myPid()))));
    }

    /** Publish the loopback tool proxy endpoint for chroot local tools; null removes it. */
    private void publishToolProxy(String endpoint) {
        java.io.File directory = new java.io.File(getFilesDir(), "codex-tools");
        java.io.File target = new java.io.File(directory, "proxy.json");
        try {
            if (endpoint == null) {
                java.nio.file.Files.deleteIfExists(target.toPath());
                return;
            }
            if (!directory.isDirectory() && !directory.mkdirs()) return;
            byte[] bytes = ("{\"endpoint\":\"" + endpoint + "\"}\n")
                    .getBytes(java.nio.charset.StandardCharsets.UTF_8);
            java.io.File temporary = new java.io.File(directory, ".proxy.json.tmp");
            try (java.io.FileOutputStream output = new java.io.FileOutputStream(temporary)) {
                output.write(bytes);
            }
            java.nio.file.Files.move(temporary.toPath(), target.toPath(),
                    java.nio.file.StandardCopyOption.REPLACE_EXISTING);
        } catch (Exception ignored) {
            // Tools fall back to a direct connection attempt when unavailable.
        }
    }
}
