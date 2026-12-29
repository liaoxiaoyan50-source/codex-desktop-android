/* APK-owned entrypoint for app-private scripts; Android never executes a
 * writable script as an ELF. No privileges or resident process are added. */
#define _POSIX_C_SOURCE 200809L
#include <errno.h>
#include <limits.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

extern char **environ;

/* Extract the application id from an installed launcher path such as
 * /data/app/~~<nonce>/<package>-<nonce>/lib/arm64/libcodex_tools_launcher.so.
 * Android package ids never contain '-', so the component before "/lib/arm64/"
 * is split at its first '-'. Returns 0 on success, -1 when the path has no
 * recognizable installed APK layout. */
static int installed_package(const char *executable, char *out, size_t capacity) {
    /* Accept the full /proc/self/exe form ending in
     * "/lib/arm64/libcodex_tools_launcher.so" and a path already trimmed to
     * ".../lib/arm64": the package component is the directory segment that
     * precedes "/lib/arm64", never the architecture directory itself. */
    static const char marker[] = "/lib/arm64";
    const char *lib = strstr(executable, marker);
    if (lib == NULL || strncmp(executable, "/data/app/", 10) != 0) return -1;
    const char *after = lib + sizeof(marker) - 1;
    if (*after != '\0' && *after != '/') return -1;
    const char *end = lib;
    const char *start = end;
    while (start > executable && start[-1] != '/') start--;
    /* The package component must sit below the /data/app root itself, never
     * directly under it: /data/app/lib/arm64/x.so is not an installed APK. */
    if (start <= executable + 9 || start == end) return -1;
    const char *dash = memchr(start, '-', (size_t)(end - start));
    size_t length = dash != NULL ? (size_t)(dash - start) : (size_t)(end - start);
    if (length == 0 || length >= capacity) return -1;
    for (size_t i = 0; i < length; ++i) {
        char c = start[i];
        int ok = (c >= 'a' && c <= 'z') || (c >= '0' && c <= '9') || c == '_' || c == '.';
        if (!ok || (i == 0 && c == '.')) return -1;
    }
    memcpy(out, start, length);
    out[length] = '\0';
    return 0;
}

int main(int argc, char **argv) {
    static const char *names[] = {"codex-tools", "git", "make", "python3", "pip3", "rg",
                                  "node", "npm", "npx",
                                  "gcc", "g++", "diff", "tar", "gzip", "xz", "jq", "curl",
                                  "workspace-node", "workspace-python3", "pnpm", "pdftoppm", "pdftotext",
                                  "pdfinfo", "libreoffice", "soffice", "heif-convert", "JxrDecApp"};
    const char *name = strrchr(argv[0], '/');
    name = name ? name + 1 : argv[0];
    int known = 0;
    for (size_t i = 0; i < sizeof names / sizeof names[0]; ++i)
        if (strcmp(name, names[i]) == 0) known = 1;
    if (!known || getuid() == 0) {
        fputs("codex: use an installed command under the ordinary application UID\n", stderr);
        return 64;
    }
    char executable[PATH_MAX], python[PATH_MAX], script[PATH_MAX];
    ssize_t n = readlink("/proc/self/exe", executable, sizeof executable - 1);
    if (n < 0 || (size_t)n >= sizeof executable - 1) return 71;
    executable[n] = '\0';
    /* Derive the application id from the full launcher path BEFORE trimming
     * the file name: installed_package() looks for the "/lib/arm64/" marker,
     * which the truncation below removes. Run92 failed every command with
     * exit 71 because this call came after trimming the last path component. */
    char package[256];
    if (installed_package(executable, package, sizeof package) != 0) {
        fputs("codex: cannot identify the installed application id\n", stderr);
        return 71;
    }
    char *slash = strrchr(executable, '/');
    if (!slash || strncmp(executable, "/data/app/", 10) != 0) return 71;
    *slash = '\0';
    int size = snprintf(python, sizeof python, "%s/libcodex_python_cli.so", executable);
    if (size < 0 || (size_t)size >= sizeof python) return 71;
    size = snprintf(script, sizeof script,
        "/data/user/%u/%s/files/codex-tools/codex_tools.py", (unsigned)getuid() / 100000, package);
    if (size < 0 || (size_t)size >= sizeof script) return 71;
    char **arguments = calloc((size_t)argc + 6, sizeof *arguments);
    if (!arguments) return 71;
    int next = 0;
    arguments[next++] = python;
    arguments[next++] = "-I";
    arguments[next++] = "-B";
    arguments[next++] = script;
    if (strcmp(name, "codex-tools") != 0) arguments[next++] = (char *)name;
    for (int i = 1; i < argc; ++i) arguments[next++] = argv[i];
    arguments[next] = NULL;
    execve(python, arguments, environ);
    int error = errno;
    fprintf(stderr, "codex: cannot start native Python: %s\n", strerror(error));
    free(arguments);
    return error == ENOENT ? 127 : 126;
}
