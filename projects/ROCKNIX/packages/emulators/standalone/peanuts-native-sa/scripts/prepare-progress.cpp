// SPDX-License-Identifier: GPL-3.0-or-later

#include <QApplication>
#include <QCloseEvent>
#include <QFile>
#include <QLabel>
#include <QLocale>
#include <QProcess>
#include <QProgressBar>
#include <QPushButton>
#include <QRegularExpression>
#include <QSocketNotifier>
#include <QTimer>
#include <QVBoxLayout>
#include <QWidget>

#include <cerrno>
#include <csignal>
#include <cstdio>
#include <fcntl.h>
#include <sys/prctl.h>
#include <unistd.h>

static int signal_pipe[2];

static void handle_signal(int sig) {
    int saved_errno = errno;
    (void)write(signal_pipe[1], &sig, sizeof sig);
    errno = saved_errno;
}

class Window : public QWidget {
public:
    bool running = true;

protected:
    void closeEvent(QCloseEvent *event) override {
        if (running) event->ignore();
        else event->accept();
    }
};

int main(int argc, char **argv) {
    if (argc < 3) {
        std::fprintf(stderr, "Usage: peanuts-prepare-progress LOG COMMAND [ARG...]\n");
        return 2;
    }
    if (pipe2(signal_pipe, O_CLOEXEC | O_NONBLOCK) < 0) {
        std::perror("Peanuts progress: pipe");
        return 2;
    }
    struct sigaction action {};
    action.sa_handler = handle_signal;
    sigemptyset(&action.sa_mask);
    if (sigaction(SIGTERM, &action, nullptr) < 0 || sigaction(SIGINT, &action, nullptr) < 0) {
        std::perror("Peanuts progress: sigaction");
        return 2;
    }
    pid_t parent = getppid();
    if (parent <= 1 || prctl(PR_SET_PDEATHSIG, SIGTERM) < 0 || getppid() != parent) {
        std::fprintf(stderr, "Peanuts progress: parent process unavailable\n");
        return 2;
    }

    QFile log(QString::fromLocal8Bit(argv[1]));
    QString program = QString::fromLocal8Bit(argv[2]);
    QStringList args;
    for (int i = 3; i < argc; ++i) args.append(QString::fromLocal8Bit(argv[i]));

    QApplication app(argc, argv);
    Window window;
    window.setWindowTitle(QStringLiteral("Peanuts Native"));
    auto *layout = new QVBoxLayout(&window);
    auto *title = new QLabel(QStringLiteral("Preparing game"), &window);
    QFont font = title->font();
    font.setPointSize(font.pointSize() + 6);
    font.setBold(true);
    title->setFont(font);
    auto *stage = new QLabel(QStringLiteral("Checking game data..."), &window);
    stage->setWordWrap(true);
    stage->setTextFormat(Qt::PlainText);
    auto *bar = new QProgressBar(&window);
    bar->setRange(0, 0);
    auto *detail = new QLabel(&window);
    detail->setWordWrap(true);
    auto *close = new QPushButton(QStringLiteral("Close"), &window);
    close->hide();
    layout->addStretch();
    layout->addWidget(title);
    layout->addWidget(stage);
    layout->addWidget(bar);
    layout->addWidget(detail);
    layout->addWidget(close);
    layout->addStretch();
    QObject::connect(close, &QPushButton::clicked, &window, &QWidget::close);

    QProcess process;
    process.setProcessChannelMode(QProcess::MergedChannels);
    process.setChildProcessModifier([parent = getpid()] {
        if (setpgid(0, 0) < 0 || prctl(PR_SET_PDEATHSIG, SIGTERM) < 0 || getppid() != parent) _exit(127);
    });
    QByteArray pending;
    QString lastError;
    bool logFailed = false;
    int result = 2;
    auto stop = [&process] {
        qint64 pid = process.processId();
        if (pid > 0) {
            kill(-static_cast<pid_t>(pid), SIGTERM);
            process.waitForFinished(2000);
            kill(-static_cast<pid_t>(pid), SIGKILL);
            process.waitForFinished(2000);
        }
    };
    auto setProgress = [&](QString current, QString maximum) {
        current.remove(QLatin1Char(','));
        maximum.remove(QLatin1Char(','));
        bool okDone = false, okTotal = false;
        qlonglong done = current.toLongLong(&okDone);
        qlonglong total = maximum.toLongLong(&okTotal);
        if (!okDone || !okTotal || total <= 0 || done > total) return;
        bar->setRange(0, 1000);
        bar->setValue(static_cast<int>(1000.0 * done / total));
        detail->setText(QStringLiteral("%1 / %2").arg(QLocale().toString(done), QLocale().toString(total)));
    };
    auto parse = [&](const QByteArray &line) {
        QString text = QString::fromUtf8(line).trimmed();
        if (text.startsWith(QStringLiteral("[RED] "))) lastError = text.mid(6);
        if (text.startsWith(QStringLiteral("stage: "))) {
            stage->setText(text.mid(7));
            bar->setRange(0, 0);
            detail->clear();
            static const QRegularExpression counts(QStringLiteral("(\\d[\\d,]*) of (\\d[\\d,]*)"));
            auto match = counts.match(text);
            if (match.hasMatch()) setProgress(match.captured(1), match.captured(2));
            return;
        }
        static const QRegularExpression progress(QStringLiteral("^progress (\\d+) (\\d+) ([\\w-]+)$"));
        auto match = progress.match(text);
        if (!match.hasMatch()) return;
        QString phase = match.captured(3);
        if (phase == QStringLiteral("library")) {
            stage->setText(QStringLiteral("Building the shader library"));
            bar->setRange(0, 0);
            detail->clear();
        } else if (phase == QStringLiteral("check")) {
            stage->setText(QStringLiteral("Checking the shader library"));
            bar->setRange(0, 0);
            detail->clear();
        } else if (phase == QStringLiteral("done")) {
            stage->setText(QStringLiteral("Finishing shader preparation"));
            bar->setRange(0, 0);
            detail->clear();
        } else {
            stage->setText(phase == QStringLiteral("translate") ? QStringLiteral("Translating shaders")
                                                                 : QStringLiteral("Preparing: %1").arg(phase));
            setProgress(match.captured(1), match.captured(2));
        }
    };
    auto readOutput = [&] {
        QByteArray bytes = process.readAll();
        if (!bytes.isEmpty() && !logFailed && log.write(bytes) != bytes.size()) {
            logFailed = true;
            lastError = QStringLiteral("Could not write the preparation log: %1").arg(log.errorString());
            stop();
        }
        pending += bytes;
        qsizetype newline;
        while ((newline = pending.indexOf('\n')) >= 0) {
            parse(pending.left(newline));
            pending.remove(0, newline + 1);
        }
        if (pending.size() > 65536) pending = pending.right(65536);
    };
    QObject::connect(&process, &QProcess::readyRead, &window, readOutput);
    auto fail = [&](const QString &message) {
        window.running = false;
        title->setText(QStringLiteral("Preparation failed"));
        stage->setText(message);
        bar->hide();
        detail->setText(QStringLiteral("Log: %1").arg(log.fileName()));
        close->show();
        close->setFocus();
        QTimer::singleShot(15000, &app, &QCoreApplication::quit);
    };
    QObject::connect(&process, &QProcess::errorOccurred, &window, [&](QProcess::ProcessError error) {
        if (error == QProcess::FailedToStart) fail(process.errorString());
    });
    QObject::connect(&process, &QProcess::finished, &window, [&](int code, QProcess::ExitStatus status) {
        readOutput();
        if (!pending.isEmpty()) parse(pending);
        if (!log.flush()) {
            logFailed = true;
            lastError = QStringLiteral("Could not flush the preparation log: %1").arg(log.errorString());
        }
        if (status == QProcess::NormalExit && code == 0 && !logFailed) {
            result = 0;
            window.running = false;
            app.quit();
        } else {
            fail(lastError.isEmpty() ? QStringLiteral("See the log for details.") : lastError);
        }
    });
    QSocketNotifier notifier(signal_pipe[0], QSocketNotifier::Read);
    QObject::connect(&notifier, &QSocketNotifier::activated, &window, [&] {
        int sig = SIGTERM;
        (void)read(signal_pipe[0], &sig, sizeof sig);
        notifier.setEnabled(false);
        stop();
        result = 128 + sig;
        app.quit();
    });
    window.showFullScreen();
    if (log.open(QIODevice::WriteOnly | QIODevice::Truncate)) {
        process.start(program, args);
    } else {
        std::fprintf(stderr, "Peanuts progress: cannot open log: %s\n", qPrintable(log.errorString()));
        fail(QStringLiteral("Cannot open the preparation log: %1").arg(log.errorString()));
    }
    app.exec();
    stop();
    return result;
}
