// SPDX-License-Identifier: GPL-3.0-or-later

#include <QApplication>
#include <QDialog>
#include <QDialogButtonBox>
#include <QGuiApplication>
#include <QInputMethod>
#include <QLabel>
#include <QLineEdit>
#include <QProcess>
#include <QPushButton>
#include <QTimer>
#include <QVBoxLayout>

#include <cerrno>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <signal.h>
#include <sys/prctl.h>
#include <unistd.h>

static bool read_all(void *data, size_t size) {
    auto *p = static_cast<char *>(data);
    while (size) {
        ssize_t n = read(STDIN_FILENO, p, size);
        if (n < 0 && errno == EINTR) continue;
        if (n <= 0) return false;
        p += n;
        size -= static_cast<size_t>(n);
    }
    return true;
}

static bool write_all(const QByteArray &text) {
    const char *p = text.constData();
    size_t size = static_cast<size_t>(text.size());
    while (size) {
        ssize_t n = write(STDOUT_FILENO, p, size);
        if (n < 0 && errno == EINTR) continue;
        if (n <= 0) return false;
        p += n;
        size -= static_cast<size_t>(n);
    }
    return true;
}

int main(int argc, char **argv) {
    char *end = nullptr;
    long parent = argc == 2 ? std::strtol(argv[1], &end, 10) : 0;
    if (parent <= 1 || !end || *end || prctl(PR_SET_PDEATHSIG, SIGTERM) < 0 || getppid() != parent) {
        std::fprintf(stderr, "Peanuts keyboard: parent process unavailable\n");
        return 2;
    }
    uint32_t header[6];
    if (!read_all(header, sizeof header)) {
        std::fprintf(stderr, "Peanuts keyboard: cannot read request\n");
        return 2;
    }
    QString fields[4];
    for (int i = 0; i < 4; ++i) {
        if (header[i] > 65536) {
            std::fprintf(stderr, "Peanuts keyboard: request too large\n");
            return 2;
        }
        QByteArray bytes(static_cast<qsizetype>(header[i]), '\0');
        if (!read_all(bytes.data(), static_cast<size_t>(bytes.size()))) {
            std::fprintf(stderr, "Peanuts keyboard: incomplete request\n");
            return 2;
        }
        fields[i] = QString::fromUtf8(bytes);
    }
    QApplication app(argc, argv);
    QDialog dialog;
    dialog.setWindowTitle(fields[0].isEmpty() ? QStringLiteral("Text input") : fields[0]);
    auto *layout = new QVBoxLayout(&dialog);
    if (!fields[0].isEmpty()) {
        auto *label = new QLabel(fields[0], &dialog);
        label->setWordWrap(true);
        layout->addWidget(label);
    }
    if (!fields[1].isEmpty()) {
        auto *label = new QLabel(fields[1], &dialog);
        label->setWordWrap(true);
        layout->addWidget(label);
    }
    auto *entry = new QLineEdit(fields[3], &dialog);
    entry->setPlaceholderText(fields[2]);
    if (header[4] > 0 && header[4] <= 32767) entry->setMaxLength(static_cast<int>(header[4]));
    layout->addWidget(entry);
    auto *buttons = new QDialogButtonBox(QDialogButtonBox::Ok | QDialogButtonBox::Cancel, &dialog);
    layout->addWidget(buttons);
    auto *ok = buttons->button(QDialogButtonBox::Ok);
    auto update = [entry, ok, minimum = header[5]] {
        ok->setEnabled(static_cast<uint32_t>(entry->text().size()) >= minimum);
    };
    QObject::connect(entry, &QLineEdit::textChanged, &dialog, update);
    QObject::connect(buttons, &QDialogButtonBox::accepted, &dialog, &QDialog::accept);
    QObject::connect(buttons, &QDialogButtonBox::rejected, &dialog, &QDialog::reject);
    update();
    layout->addStretch();
    entry->setFocus();
    dialog.showFullScreen();
    QTimer::singleShot(300, &dialog, [] {
        QGuiApplication::inputMethod()->show();
        if (QGuiApplication::platformName() != QStringLiteral("wayland")) return;
        QProcess keyboard;
        keyboard.setProgram(QStringLiteral("/bin/bash"));
        keyboard.setArguments({QStringLiteral("-c"), QStringLiteral(
            ". /etc/profile; "
            "type kwin_keyboard >/dev/null 2>&1 || exit 0; "
            "bus=unix:path=${XDG_RUNTIME_DIR:-/var/run/0-runtime-dir}/bus; "
            "visible=$(dbus-send --bus=\"$bus\" --print-reply --dest=org.kde.KWin "
            "/VirtualKeyboard org.freedesktop.DBus.Properties.Get "
            "string:org.kde.kwin.VirtualKeyboard string:visible 2>/dev/null) || exit 0; "
            "case \"$visible\" in *'boolean true'*) exit 0;; esac; "
            "kwin_keyboard toggle")});
        keyboard.setStandardInputFile(QProcess::nullDevice());
        keyboard.setStandardOutputFile(QProcess::nullDevice());
        if (!keyboard.startDetached()) std::fprintf(stderr, "Peanuts keyboard: cannot start system keyboard\n");
    });
    if (dialog.exec() != QDialog::Accepted) return 1;
    if (!write_all(entry->text().toUtf8())) {
        std::fprintf(stderr, "Peanuts keyboard: cannot return text\n");
        return 2;
    }
    return 0;
}
