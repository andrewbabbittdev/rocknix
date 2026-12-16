// SPDX-License-Identifier: GPL-3.0-or-later

#include <errno.h>
#include <spawn.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/wait.h>
#include <unistd.h>

extern char **environ;

static int send_all(int fd, const void *data, size_t size) {
    const char *p = data;
    while (size) {
        ssize_t n = send(fd, p, size, MSG_NOSIGNAL);
        if (n < 0 && errno == EINTR) continue;
        if (n <= 0) return 0;
        p += n;
        size -= (size_t)n;
    }
    return 1;
}

int rocknix_text_input(void *ctx, const char *title, const char *sub, const char *guide,
                       const char *initial, int max_chars, int min_chars, char *out, int out_cap) {
    (void)ctx;
    if (!out || out_cap <= 0) return 0;
    const char *fields[] = {title, sub, guide, initial};
    uint32_t header[6];
    for (int i = 0; i < 4; ++i) {
        size_t len = strlen(fields[i]);
        if (len > 65536) {
            fprintf(stderr, "[RED] [front] keyboard request too large\n");
            return 0;
        }
        header[i] = (uint32_t)len;
    }
    header[4] = max_chars > 0 ? (uint32_t)max_chars : 0;
    header[5] = min_chars > 0 ? (uint32_t)min_chars : 0;
    int fd[2];
    if (socketpair(AF_UNIX, SOCK_STREAM | SOCK_CLOEXEC, 0, fd) < 0) {
        perror("[RED] [front] keyboard socket");
        return 0;
    }
    posix_spawn_file_actions_t actions;
    int err = posix_spawn_file_actions_init(&actions);
    if (err) {
        fprintf(stderr, "[RED] [front] keyboard spawn actions: %s\n", strerror(err));
        close(fd[0]); close(fd[1]);
        return 0;
    }
    err = posix_spawn_file_actions_adddup2(&actions, fd[1], STDIN_FILENO);
    if (!err) err = posix_spawn_file_actions_adddup2(&actions, fd[1], STDOUT_FILENO);
    if (!err) err = posix_spawn_file_actions_addclose(&actions, fd[0]);
    if (!err) err = posix_spawn_file_actions_addclose(&actions, fd[1]);
    pid_t pid;
    char parent[32];
    snprintf(parent, sizeof parent, "%ld", (long)getpid());
    char *argv[] = {"/usr/bin/peanuts-text-input", parent, NULL};
    if (!err) err = posix_spawn(&pid, argv[0], &actions, NULL, argv, environ);
    posix_spawn_file_actions_destroy(&actions);
    close(fd[1]);
    if (err) {
        fprintf(stderr, "[RED] [front] cannot launch keyboard: %s\n", strerror(err));
        close(fd[0]);
        return 0;
    }
    int ok = send_all(fd[0], header, sizeof header);
    for (int i = 0; ok && i < 4; ++i) ok = send_all(fd[0], fields[i], header[i]);
    if (shutdown(fd[0], SHUT_WR) < 0) ok = 0;
    size_t used = 0;
    char buf[1024];
    ssize_t n;
    while ((n = read(fd[0], buf, sizeof buf)) != 0) {
        if (n < 0) {
            if (errno == EINTR) continue;
            ok = 0;
            break;
        }
        if ((size_t)n >= (size_t)out_cap - used) ok = 0;
        else if (ok) { memcpy(out + used, buf, (size_t)n); used += (size_t)n; }
    }
    close(fd[0]);
    int status;
    while (waitpid(pid, &status, 0) < 0) {
        if (errno == EINTR) continue;
        perror("[RED] [front] keyboard wait");
        return 0;
    }
    if (!ok || !WIFEXITED(status) || WEXITSTATUS(status) > 1) {
        fprintf(stderr, "[RED] [front] keyboard failed or returned too much text\n");
        return 0;
    }
    if (WEXITSTATUS(status) == 1) return 0;
    out[used] = '\0';
    return 1;
}
