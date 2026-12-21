"""python -m argos: start the server and open the window."""
import argparse
import json
import logging
import sys
import threading
import time
import urllib.request

from .config import ROOT, Config

sys.path.insert(0, str(ROOT))
try:
    import tls_bootstrap

    tls_bootstrap.install()  # antivirus software that re-signs HTTPS; before any connection
except ImportError:
    pass

from . import applog, desktop, providers
from .server import App, create_server
from .vision import Vision

log = logging.getLogger("argos")


def window_url(port, token):
    return f"http://localhost:{port}/#{token}"


def running_instance(runtime):
    """URL of an instance that is already up, so a second launch only opens a window."""
    try:
        data = json.loads(runtime.read_text(encoding="utf-8"))
        request = urllib.request.Request(providers.near(f"http://localhost:{data['port']}/api/ping"),
                                         headers={"X-Argos-Token": data["token"],
                                                  "Host": f"localhost:{data['port']}"})
        with urllib.request.urlopen(request, timeout=2) as response:
            if json.load(response).get("app") == "argos":
                return window_url(data["port"], data["token"])
    except (OSError, ValueError, KeyError):
        pass
    return None


def main():
    parser = argparse.ArgumentParser(description="Argos")
    parser.add_argument("--port", type=int, default=0)
    parser.add_argument("--no-window", action="store_true", help="do not open a window")
    parser.add_argument("--no-vision", action="store_true", help="no camera or detectors")
    parser.add_argument("--startup", action="store_true", help="launched by Windows at sign-in")
    parser.add_argument("-p", "--prompt", help="answer this in the terminal and exit, without a window")
    parser.add_argument("--allow", action="store_true", help="with -p: let it write, run and browse without asking")
    parser.add_argument("--model", default="", help="with -p: the model to use, by its name in Argos")
    parser.add_argument("--folder", default="", help="with -p: the working folder (default: the one in Settings)")
    parser.add_argument("--quiet", action="store_true", help="with -p: only the answer, not the steps")
    args = parser.parse_args()

    config = Config()
    if args.prompt is not None:
        from . import headless

        prompt = sys.stdin.read() if args.prompt == "-" else args.prompt
        applog.setup(config.home)
        sys.exit(headless.run(config, prompt, args.allow, args.model, args.folder, args.quiet))
    runtime = config.home / "runtime.json"
    existing = running_instance(runtime)
    if existing:
        if not args.no_window:
            desktop.open_window(existing, config.home / "browser")
        return

    applog.setup(config.home)
    app = App(config, None if args.no_vision else Vision(config))
    server = create_server(app, args.port)
    port = server.server_port
    runtime.write_text(json.dumps({"port": port, "token": app.token}), encoding="utf-8")
    log.info("Argos started on port %d", port)
    if config.data["app"]["phone"]:
        app.remote.start()
    app.voice.resume()
    hidden = args.no_window or (args.startup and config.data["app"]["start_minimized"])
    if not hidden:
        desktop.open_window(window_url(port, app.token), config.home / "browser")

    def watch():
        start = time.monotonic()
        while True:
            time.sleep(1)
            # A silent launch waits for the user to open a window, however long that takes
            waited = 0 if hidden else time.monotonic() - start
            if app.should_exit(waited):
                break
        log.info("Closing")
        server.shutdown()

    threading.Thread(target=watch, daemon=True).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        app.stop()
        app.quit.set()
        app.close()
        if app.vision:
            app.vision.stop()
            app.vision.describer.stop()
        runtime.unlink(missing_ok=True)


if __name__ == "__main__":
    main()
