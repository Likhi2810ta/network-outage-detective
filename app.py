"""
Internet Outage Detective — Flask app entry point.

Run with:
    python app.py

Then open http://127.0.0.1:5050 in a browser on the SAME machine you
want to diagnose (the diagnostics run against the local device's own
network stack, so this must run on the computer having the problem,
not on a remote server).
"""

from flask import Flask, Response, abort, jsonify, render_template, request

import diagnostics
import history
import live
import scanner
import tools

app = Flask(__name__)

ALLOWED_HOSTS = {"127.0.0.1", "localhost"}


@app.before_request
def local_requests_only():
    """
    Binding to 127.0.0.1 does not stop a web page open in your browser from
    calling this server. Checking the Host header blocks DNS rebinding, and
    requiring a JSON body on POSTs blocks cross-site form/fetch requests.
    """
    if request.host.rsplit(":", 1)[0] not in ALLOWED_HOSTS:
        abort(403)
    if request.method == "POST" and not request.is_json:
        abort(415)


@app.route("/")
def index():
    return render_template("index.html")


@app.post("/api/diagnose")
def api_diagnose():
    result = diagnostics.run_diagnosis()
    try:
        history.save(result)
    except Exception:  # a locked or read-only database must not hide the diagnosis
        app.logger.exception("Could not save the run to history")
    return jsonify(result)


@app.post("/api/speed")
def api_speed():
    # A standalone check — deliberately independent of /api/diagnose so the
    # speed card can be tested on its own, any time, without re-running the
    # full device/router/DNS/internet chain.
    return jsonify(diagnostics.check_speed())


@app.post("/api/live")
def api_live():
    return jsonify(live.sample())


@app.post("/api/scan")
def api_scan():
    try:
        return jsonify(scanner.scan())
    except ValueError as exc:
        return jsonify(ok=False, output=str(exc)), 400


@app.get("/api/netinfo")
def api_netinfo():
    return jsonify(tools.network_info())


@app.post("/api/tools/<name>")
def api_tool(name):
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return jsonify(ok=False, output="Invalid request."), 400
    host = body.get("host")
    actions = {
        "dns": lambda: tools.dns_lookup(host),
        "ping": lambda: tools.ping(host),
        "port": lambda: tools.port_check(host, body.get("port")),
        "trace": lambda: tools.traceroute(host),
    }
    if name not in actions:
        abort(404)
    try:
        return jsonify(actions[name]())
    except ValueError as exc:
        return jsonify(ok=False, output=str(exc)), 400


@app.get("/api/history")
def api_history():
    limit = max(1, min(request.args.get("limit", 100, type=int), history.MAX_ROWS))
    runs = history.recent(limit)
    return jsonify(runs=runs, summary=history.summarize(runs))


@app.get("/api/history.csv")
def api_history_csv():
    return Response(
        history.to_csv(), mimetype="text/csv",
        headers={"Content-Disposition": "attachment; filename=outage-history.csv"},
    )


@app.post("/api/history/clear")
def api_history_clear():
    history.clear()
    return jsonify(ok=True)


if __name__ == "__main__":
    # host="127.0.0.1": only reachable from this machine, which is the
    # point — we're diagnosing THIS machine's connection.
    app.run(host="127.0.0.1", port=5050, debug=False)
