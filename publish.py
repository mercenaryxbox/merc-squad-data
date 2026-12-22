#!/usr/bin/env python3
"""Publishes a read-only copy of the squad's match stats and clan leaderboard for the clan app.

The Pi only sends data out. Nothing on it is opened to the internet, and only
the fields listed below ever leave it.
"""
import datetime, fcntl, json, os, subprocess, time, urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
API = os.environ.get("MERC_API", "http://127.0.0.1:3500/api/")
REMOTE = os.environ.get("MERC_REMOTE", "git@github.com:mercenaryxbox/merc-squad-data.git")
MATCH = ["match_id", "match_date", "map_name", "game_mode", "match_type", "team_place", "tracked_player"]
PLAYER = ["name", "kills", "damage", "assists", "knocks", "headshot_kills", "longest_kill",
          "survival_time", "revives", "win_place", "killStreaks"]
STATS = ["kills", "damage", "revives", "mvps"]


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


def only(d, keys):
    return {k: d[k] for k in keys if k in d}


def optional(path):
    try:
        return api(path)
    except Exception as e:
        print("Skipped", path, e)
        return None


def board():
    """The clan's monthly leaderboard: gamertags and totals only."""
    b = optional("leaderboards")
    if not b or not b.get("standings"):
        return None
    out = only(b, ["full_squad_only", "current_month", "current_month_label"])
    out["members"] = [only(m, ["gamertag", "enabled"]) for m in b.get("members", [])]
    # Someone removed from the clan can still have totals on the Pi; don't publish those.
    current = {str(m["gamertag"]).lower() for m in out["members"]}
    out["standings"] = {k: [only(r, ["name", "kills", "damage", "revives", "mvps", "games"])
                            for r in b["standings"].get(k, []) if str(r.get("name")).lower() in current]
                        for k in STATS}
    out["previous_month"] = [
        dict(only(p, ["month", "label"]),
             champions={k: only(c, ["name", "value"] + STATS) for k, c in (p.get("champions") or {}).items() if k in STATS and c})
        for p in (b.get("previous_month") or [])[:3]]
    return out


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
    dinners, stream = optional("chicken-dinners"), optional("stream-session")
    return {"players": players, "matches": out, "board": board(),
            "dinners": dinners and only(dinners, ["period", "count", "allTimeCount"]),
            "stream": stream and only(stream, ["is_live", "started_at", "ended_at", "kills", "damage", "wins"]
                                      + ([] if stream.get("is_live") else ["duration_seconds"]))}


def git(*args):
    env = dict(os.environ, GIT_SSH_COMMAND="ssh -i '%s/key' -o IdentitiesOnly=yes -o StrictHostKeyChecking=accept-new" % HERE)
    subprocess.run(["git", "-C", HERE + "/data", "-c", "user.name=Merc Pi", "-c", "user.email=pi@localhost", *args],
                   check=True, env=env, timeout=120)


def main():
    lock = open(HERE + "/lock", "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return  # the previous run is still sending
    data = build()
    os.makedirs(HERE + "/data", exist_ok=True)
    path, sent = HERE + "/data/clan.json", HERE + "/last-sent"
    try:
        old = json.load(open(path))
        old.pop("updated", None)
        # Unchanged stats are re-sent hourly, or every 5 minutes while live so the badge stays fresh.
        gap = 290 if (data["stream"] or {}).get("is_live") else 3600
        if old == data and time.time() - os.path.getmtime(sent) < gap:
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
