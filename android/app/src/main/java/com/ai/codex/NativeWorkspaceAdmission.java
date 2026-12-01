package com.ai.codex;

import android.system.Os;
import android.system.OsConstants;
import android.system.StructStat;
import android.util.Log;
import java.io.File;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.FileVisitOption;
import java.nio.file.FileVisitResult;
import java.nio.file.Files;
import java.nio.file.LinkOption;
import java.nio.file.Path;
import java.nio.file.SimpleFileVisitor;
import java.nio.file.attribute.BasicFileAttributes;
import java.text.SimpleDateFormat;
import java.util.EnumSet;
import java.util.LinkedHashMap;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.TreeSet;

/**
 * Keep the native executor workspace inside its exact admission contract.
 *
 * <p>An in-place APK update inherits {@code files/projects}. Older builds and
 * ordinary guest commands can leave entries the native backend deliberately
 * refuses: a symlink to shared storage, a hard-linked file, a Unix socket or
 * FIFO in {@code .codex-tmp}, or a file created under a previous Android UID.
 * The backend then aborts the whole app-server with "Workspace contains an
 * unsupported alias, owner or file kind", which the desktop reports as a crash.
 *
 * <p>This guard never rewrites user content. The disposable {@code .codex-tmp}
 * directory is deleted, and any top-level project containing an unsupported
 * entry is moved intact to {@code files/projects-quarantine-<time>/}. A bounded
 * diagnostic is always written so the next export identifies exactly what was
 * moved and why. A clean install has nothing to do.
 */
final class NativeWorkspaceAdmission {
    private static final int MAX_DEPTH = 64;
    private static final int MAX_ENTRIES = 200000;
    private static final int MAX_REPORTED = 400;
    private static final String DIAGNOSTIC = "native-workspace-diagnostic.log";

    private NativeWorkspaceAdmission() { }

    static void prepare(File files, File workspace, int uid) {
        StringBuilder report = new StringBuilder();
        report.append("workspace=").append(workspace.getPath()).append('\n');
        try {
            deleteTree(new File(workspace, ".codex-tmp"));
            report.append("removed=.codex-tmp\n");
        } catch (Exception error) {
            report.append("temporary-directory-error=").append(error).append('\n');
        }

        final Path root = workspace.toPath();
        final Set<String> offenders = new TreeSet<>();
        final Map<String, String> reasons = new LinkedHashMap<>();
        final int[] count = {0};
        try {
            Files.walkFileTree(root, EnumSet.noneOf(FileVisitOption.class), MAX_DEPTH,
                    new SimpleFileVisitor<Path>() {
                private FileVisitResult visited(Path path, boolean directory) {
                    if (++count[0] > MAX_ENTRIES) return FileVisitResult.TERMINATE;
                    String relative = relative(root, path);
                    try {
                        StructStat stat = Os.lstat(path.toString());
                        boolean isDirectory = OsConstants.S_ISDIR(stat.st_mode);
                        boolean isRegular = OsConstants.S_ISREG(stat.st_mode);
                        String reason = null;
                        if (stat.st_uid != uid) reason = "uid=" + stat.st_uid;
                        else if (!isDirectory && !isRegular)
                            reason = "kind=" + Integer.toOctalString(stat.st_mode & 0170000);
                        else if (isRegular && stat.st_nlink != 1) reason = "links=" + stat.st_nlink;
                        else if (isRegular && path.getFileName().toString().equals(".git"))
                            reason = "gitdir-pointer";
                        if (reason != null) {
                            offenders.add(relative);
                            reasons.put(relative, reason);
                        }
                    } catch (Exception error) {
                        offenders.add(relative);
                        reasons.put(relative, "lstat:" + error.getClass().getSimpleName());
                    }
                    return FileVisitResult.CONTINUE;
                }
                @Override public FileVisitResult preVisitDirectory(Path directory, BasicFileAttributes attributes) {
                    return directory.equals(root) ? FileVisitResult.CONTINUE : visited(directory, true);
                }
                @Override public FileVisitResult visitFile(Path file, BasicFileAttributes attributes) {
                    return visited(file, false);
                }
                @Override public FileVisitResult visitFileFailed(Path file, IOException error) {
                    offenders.add(relative(root, file));
                    reasons.put(relative(root, file), "unreadable:" + error.getClass().getSimpleName());
                    return FileVisitResult.CONTINUE;
                }
            });
        } catch (Exception error) {
            report.append("walk-error=").append(error).append('\n');
        }

        Set<String> tops = new TreeSet<>();
        for (String relative : offenders) {
            int slash = relative.indexOf('/');
            tops.add(slash < 0 ? relative : relative.substring(0, slash));
        }
        if (!tops.isEmpty()) {
            File quarantine = new File(files, "projects-quarantine-" + new SimpleDateFormat(
                    "yyyyMMdd-HHmmss", Locale.ROOT).format(new java.util.Date()));
            for (String top : tops) {
                File source = new File(workspace, top);
                File target = new File(quarantine, top);
                try {
                    if (!quarantine.isDirectory() && !quarantine.mkdirs())
                        throw new IOException("cannot create quarantine directory");
                    Os.rename(source.getPath(), target.getPath());
                    report.append("quarantined=").append(top).append('\n');
                } catch (Exception error) {
                    report.append("quarantine-failed=").append(top).append(':').append(error).append('\n');
                }
            }
        }
        report.append("offenders=").append(offenders.size()).append('\n');
        int shown = 0;
        for (String relative : offenders) {
            if (shown++ >= MAX_REPORTED) { report.append("[truncated]\n"); break; }
            report.append("offender=").append(relative).append(" reason=").append(reasons.get(relative)).append('\n');
        }
        try {
            Files.write(new File(files, DIAGNOSTIC).toPath(),
                    report.toString().getBytes(StandardCharsets.UTF_8));
        } catch (Exception error) {
            Log.w("Codex", "Cannot write native workspace diagnostic", error);
        }
        if (!offenders.isEmpty()) Log.w("Codex", "Native workspace quarantined "
                + tops.size() + " top-level entr" + (tops.size() == 1 ? "y" : "ies"));
    }

    private static String relative(Path root, Path path) {
        String value = root.relativize(path).toString().replace(File.separatorChar, '/');
        return value.isEmpty() ? "." : value;
    }

    /** Delete a disposable tree without following links or crossing a mount. */
    private static void deleteTree(File root) throws IOException {
        Path path = root.toPath();
        if (!Files.exists(path, LinkOption.NOFOLLOW_LINKS)) return;
        Files.walkFileTree(path, EnumSet.noneOf(FileVisitOption.class), MAX_DEPTH,
                new SimpleFileVisitor<Path>() {
            @Override public FileVisitResult visitFile(Path file, BasicFileAttributes attributes) throws IOException {
                Files.delete(file);
                return FileVisitResult.CONTINUE;
            }
            @Override public FileVisitResult visitFileFailed(Path file, IOException error) throws IOException {
                Files.deleteIfExists(file);
                return FileVisitResult.CONTINUE;
            }
            @Override public FileVisitResult postVisitDirectory(Path directory, IOException error) throws IOException {
                if (error != null) throw error;
                Files.delete(directory);
                return FileVisitResult.CONTINUE;
            }
        });
    }
}
