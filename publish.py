#!/usr/bin/env python3
"""Publishes a read-only copy of the followed players' match stats for the clan app.

The Pi only sends data out. Nothing on it is opened to the internet, and only
the fields listed below ever leave it.
"""
import datetime, json, os, subprocess, time, urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
API = os.environ.get("MERC_API", "http://127.0.0.1:3500/api/")
REMOTE = os.environ.get("MERC_REMOTE", "git@github.com:mercenaryxbox/merc-squad-data.git")
MATCH = ["match_id", "match_date", "map_name", "game_mode", "match_type", "team_place", "tracked_player"]
PLAYER = ["name", "kills", "damage", "assists", "knocks", "headshot_kills", "longest_kill",
          "survival_time", "revives", "win_place", "killStreaks"]


def api(path):
    with urllib.request.urlopen(API + path, timeout=20) as r:
        return json.load(r)


def matches():
    for limit in (500, 100, 10):
        try:
            m = api("matches?limit=%d" % limit)
            return m if isinstance(m, list) else m["matches"]
        except Exception as e:
            err = e
    raise err


def build():
    players = [{"gamertag": p["gamertag"], "primary": bool(p.get("primary")), "enabled": p.get("enabled") is not False}
               for p in api("players")["players"]]
    names = {p["gamertag"] for p in players}
    out = []
    for m in matches():
        row = {k: m.get(k) for k in MATCH}
        if row["tracked_player"] not in names:
            row["tracked_player"] = None
        row["players"] = [{k: p[k] for k in PLAYER if k in p} for p in m.get("players", []) if p.get("name") in names]
        if row["players"]:
            out.append(row)
    return {"players": players, "matches": out}


def git(*args):
    env = dict(os.environ, GIT_SSH_COMMAND="ssh -i '%s/key' -o IdentitiesOnly=yes -o StrictHostKeyChecking=accept-new" % HERE)
    subprocess.run(["git", "-C", HERE + "/data", "-c", "user.name=Merc Pi", "-c", "user.email=pi@localhost", *args],
                   check=True, env=env, timeout=120)


def main():
    data = build()
    os.makedirs(HERE + "/data", exist_ok=True)
    path, sent = HERE + "/data/clan.json", HERE + "/last-sent"
    try:
        old = json.load(open(path))
        old.pop("updated", None)
        # Unchanged stats are only re-sent hourly, to show the Pi is still running.
        if old == data and time.time() - os.path.getmtime(sent) < 3600:
            return
    except (OSError, ValueError):
        pass
    data["updated"] = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    with open(path, "w") as f:
        json.dump(data, f, separators=(",", ":"))
    if not os.path.isdir(HERE + "/data/.git"):
        git("init", "-q")
    # One commit with no history, replaced each time, so the repository stays small.
    git("checkout", "-q", "--orphan", "next")
    git("add", "clan.json")
    git("commit", "-q", "-m", "Latest stats")
    git("branch", "-M", "next", "data")
    git("push", "-q", "--force", REMOTE, "data")
    open(sent, "w").close()
    print("Published", len(data["matches"]), "matches")


if __name__ == "__main__":
    main()
