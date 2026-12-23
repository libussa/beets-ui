"""Private worker for Beets 2.15.0. Imports a release the user has reviewed
or the files as they are, or matches a source again for another review.

`beet worker` serves requests and runs one import at a time. Each import gets
its own Beets process, because some plugins only finish their work on exit.
Reports in the feed are the only state, so a restart can settle old attempts.
"""

import os
import signal
import threading
from http.server import ThreadingHTTPServer

from beets import plugins, ui
from beetsplug.worker.api import handler
from beetsplug.worker.service import Worker
from beetsplug.worker.session import ReviewSession, run
from beetsplug.worker.watching import Watcher


class WorkerPlugin(plugins.BeetsPlugin):
    def __init__(self):
        super().__init__()
        self.config.add(
            {
                "host": "127.0.0.1",
                "port": 8338,
                "lock": None,
                # Waits before each automatic retry of a failed lookup
                "retry_minutes": [10, 60, 360, 1440],
                # Where to look for downloads that were never imported
                "downloads": [],
                "missed_minutes": 60,
                # Import what is new there. Only one watcher may do that.
                "watch": False,
                "settle_seconds": 30,
                # A file that lands after the music, and how long to wait for it
                "wait_for": "",
                "wait_seconds": 30,
            }
        )
        self.register_listener("import_task_created", self.created)
        self.early_import_stages = [self.added]

    def added(self, session, task):
        if isinstance(session, ReviewSession) and session.existing:
            session.separate(session.lib, task)
            # Later stages can still change a field that the path uses.
            copy = task.manipulate_files

            def checked(*args, **kwargs):
                session.separate(session.lib, task)
                copy(*args, **kwargs)

            task.manipulate_files = checked

    def created(self, session, task):
        return session.join(task) if isinstance(session, ReviewSession) else None

    def commands(self):
        cmd = ui.Subcommand("worker", help="Run imports requested in the UI")
        cmd.parser.add_option("--run", metavar="ATTEMPT", help="internal")
        cmd.func = self.start
        return [cmd]

    def start(self, lib, opts, args):
        if opts.run:
            return run(lib, opts.run)
        token = os.getenv("BEETS_UI_WORKER_TOKEN")
        if not token:
            raise ui.UserError("Set BEETS_UI_WORKER_TOKEN")
        # A mistyped path must not become a private lock that excludes nobody.
        lock = self.config["lock"].get() and self.config["lock"].as_filename()
        if not lock or not os.path.isfile(lock):
            raise ui.UserError("Set worker.lock to the watcher's existing lock file")
        downloads = self.config["downloads"].as_str_seq()
        if not all(map(os.path.isabs, downloads)):
            raise ui.UserError("Use absolute paths in worker.downloads")
        age = 60 * self.config["missed_minutes"].as_number()
        if age <= 0:
            raise ui.UserError("Set worker.missed_minutes above 0")
        delays = self.config["retry_minutes"].get(list)
        settle = self.config["settle_seconds"].as_number()
        if settle <= 0:
            raise ui.UserError("Set worker.settle_seconds above 0")
        watch = self.config["watch"].get(bool)
        if watch and not downloads:
            raise ui.UserError("Name the folders to watch in worker.downloads")
        worker = Worker(lib, lock, delays, downloads, age)
        awaited = self.config["wait_for"].as_str()
        wait = self.config["wait_seconds"].as_number()
        worker.watcher = Watcher(worker, watch, settle, awaited, wait)
        # For a download client, which has no business deleting albums.
        limited = os.getenv("BEETS_UI_IMPORT_TOKEN")
        address = (self.config["host"].as_str(), self.config["port"].get(int))
        with ThreadingHTTPServer(address, handler(worker, token, limited)) as server:
            signal.signal(signal.SIGTERM, worker.stop)
            signal.signal(signal.SIGINT, worker.stop)
            threading.Thread(target=server.serve_forever, daemon=True).start()
            threading.Thread(target=worker.watch, daemon=True).start()
            threading.Thread(target=worker.watcher.run, daemon=True).start()
            worker.work()
            server.shutdown()
