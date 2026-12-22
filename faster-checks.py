#!/usr/bin/env python3
"""Makes the Merc UK Squad View server notice new matches sooner.

Asks PUBG for all followed players in one request, so match lists can be 25 seconds
old instead of 10 minutes. Backs up first, and puts the old version back by itself
if the server doesn't run cleanly afterwards.   Undo: add the word undo.
"""
import json, os, re, shutil, subprocess, sys, time, urllib.request

ROOT = os.environ.get("MERC_ROOT", "/opt/merc-uk-squad-view")
FILE = ROOT + "/server/index.cjs"
BACKUP = FILE + ".backup-before-faster-checks"
STATUS = os.environ.get("MERC_STATUS", "http://127.0.0.1:3500/api/status")
WAIT = int(os.environ.get("MERC_WAIT", "150"))
MARK = "// merc-faster-checks v1"

NEW = MARK + r"""
const PLAYER_LOOKUP_FAST_MS = 25 * 1000;
const PLAYER_LOOKUP_SLOW_MS = 10 * 60 * 1000;
const playerLookupCache = new Map();
let playerBatchOffUntil = 0;
let playerLimitedUntil = 0;
let playerLookupRunning = null;
const playerLookupKey = name => String(name).trim().toLowerCase();

async function fetchPlayers(names, apiKey) {
  const url = `${PUBG_BASE}/players?filter[playerNames]=${names.map(encodeURIComponent).join(',')}`;
  const found = (await pubgFetch(url, apiKey)).data || [];
  const cachedAt = Date.now();
  for (const name of names) {
    const key = playerLookupKey(name);
    const player = names.length === 1 ? found[0] : found.find(p => playerLookupKey(p.attributes?.name) === key);
    playerLookupCache.set(key, { player: player || null, cachedAt });
  }
  console.log(`[PUBG CACHE] Refreshed ${found.length}/${names.length} players in one request`);
}

async function findPlayer(gamertag, apiKey) {
  while (playerLookupRunning) await playerLookupRunning.catch(() => {});
  const now = Date.now();
  const batching = now >= playerBatchOffUntil;
  const cached = playerLookupCache.get(playerLookupKey(gamertag));
  const fresh = entry => !!entry && now - entry.cachedAt < (batching && entry.player ? PLAYER_LOOKUP_FAST_MS : PLAYER_LOOKUP_SLOW_MS);
  if (fresh(cached)) return cached.player;
  if (now < playerLimitedUntil) {
    if (cached?.player) return cached.player;
    throw new Error('PUBG API rate limit reached (429).');
  }

  // PUBG accepts up to 10 names per request, so refresh other followed players alongside this one.
  const names = [String(gamertag).trim()];
  if (batching) {
    // If the server also looks up clan members, group those together too.
    const clan = getLeaderboard().members || [];
    const isIn = list => list.some(p => playerLookupKey(p.gamertag) === playerLookupKey(gamertag));
    const others = !isIn(getPlayers()) && isIn(clan) ? [...getPlayers(), ...clan] : getPlayers();
    for (const p of others) {
      const key = playerLookupKey(p.gamertag);
      if (names.length < 10 && p.enabled !== false && !fresh(playerLookupCache.get(key)) && !names.some(n => playerLookupKey(n) === key)) names.push(String(p.gamertag).trim());
    }
  }
  const run = fetchPlayers(names, apiKey);
  playerLookupRunning = run;
  try {
    await run;
  } catch (error) {
    if (/\(429\)/.test(error.message)) {
      playerLimitedUntil = Date.now() + 60 * 1000;
      if (cached?.player) return cached.player;
    } else if (names.length > 1 && /PUBG API error 4/.test(error.message)) {
      // Go back to one player at a time, at the old slower pace, for 10 minutes.
      playerBatchOffUntil = Date.now() + PLAYER_LOOKUP_SLOW_MS;
      console.log('[PUBG CACHE] Batch lookup refused, using single lookups for 10 minutes');
      playerLookupRunning = null;
      return findPlayer(gamertag, apiKey);
    }
    throw error;
  } finally {
    if (playerLookupRunning === run) playerLookupRunning = null;
  }
  return playerLookupCache.get(playerLookupKey(gamertag)).player;
}

// A finished match never changes, so keep the latest few instead of downloading them every check.
const matchCache = new Map();
async function getMatch(matchId, apiKey) {
  const saved = matchCache.get(matchId);
  if (saved) return JSON.parse(saved);
  const match = await pubgFetch(`${PUBG_BASE}/matches/${encodeURIComponent(matchId)}`, apiKey);
  matchCache.set(matchId, JSON.stringify(match));
  if (matchCache.size > 24) matchCache.delete(matchCache.keys().next().value);
  return match;
}"""


def stop(message):
    print("\n" + message)
    sys.exit(1)


def patch(text):
    """Returns the updated program, or None if it isn't laid out as expected."""
    a = text.find("const PLAYER_LOOKUP_CACHE_TTL_MS")
    g = text.find("async function getMatch(", a)
    b = text.find("\n}", g)
    if min(a, g, b) < 0 or b - a > 3000:
        return None
    b += 2
    rest = text[:a] + text[b:]
    if "async function findPlayer(" not in text[a:b] or re.search(r"playerLookupCache|PLAYER_LOOKUP_CACHE_TTL_MS|\bmatchCache\b", rest):
        return None
    if len(re.findall(r"function ", text[a:b])) != 2 or "async function pubgFetch(" not in rest or "function getPlayers(" not in rest or "function getLeaderboard(" not in rest:
        return None
    out, n = re.subn(r"const POLL_INTERVAL_MS\s*=[^;\n]+;", "const POLL_INTERVAL_MS = 30 * 1000;", text[:a] + NEW + text[b:])
    return out if n == 1 else None


def server():
    """Finds the running server's program and the service that owns it."""
    for pid in filter(str.isdigit, os.listdir("/proc")):
        try:
            exe = os.readlink("/proc/%s/exe" % pid)
            if os.readlink("/proc/%s/cwd" % pid) != ROOT or "node" not in os.path.basename(exe):
                continue
            unit = os.environ.get("MERC_UNIT") or (re.findall(r"([^/\n]+\.service)", open("/proc/%s/cgroup" % pid).read()) or [""])[-1]
            if unit and not unit.startswith("user@"):
                return exe, unit
        except OSError:
            continue
    return None, None


def status():
    try:
        return json.load(urllib.request.urlopen(STATUS, timeout=5))
    except Exception:
        return None


def healthy(before):
    """Waits for a full successful check after the restart."""
    end = time.time() + WAIT
    s = None
    while time.time() < end:
        time.sleep(3)
        s = status()
        if s and s.get("last_success") and s["last_success"] != before:
            return s, None
    return None, (s or {}).get("last_error") or ("no successful check yet" if s else "the server isn't answering")


def replace_with(source):
    owner = os.stat(FILE)
    tmp = FILE + ".new"
    shutil.copyfile(source, tmp)
    os.chown(tmp, owner.st_uid, owner.st_gid)
    os.chmod(tmp, owner.st_mode & 0o7777)
    os.replace(tmp, FILE)


def restart(unit):
    subprocess.run(["systemctl", "restart", unit], check=True)


def main():
    if os.geteuid():
        stop("Please run this with sudo.")
    node, unit = server()
    if not unit:
        stop("Couldn't find the running server's service. Nothing was changed.")
    if "undo" in sys.argv:
        if not os.path.exists(BACKUP):
            stop("There's no backup to go back to. Nothing was changed.")
        replace_with(BACKUP)
        restart(unit)
        os.remove(BACKUP)
        print("Your old version is back.")
        return
    text = open(FILE, encoding="utf-8", newline="").read()
    if MARK in text:
        print("Already updated. Nothing to do.")
        return
    new = patch(text)
    if new is None:
        stop("Your server file isn't laid out as expected. Nothing was changed.")
    now = status()
    if now is None:
        stop("The server isn't answering right now. Nothing was changed.")
    draft = ROOT + "/server/.faster-checks-draft.cjs"
    try:
        with open(draft, "w", encoding="utf-8", newline="") as f:
            f.write(new)
        if subprocess.run([node, "--check", draft]).returncode:
            stop("The updated file didn't pass its check. Nothing was changed.")
        shutil.copy2(FILE, BACKUP)
        replace_with(draft)
    finally:
        if os.path.exists(draft):
            os.remove(draft)
    print("Updated and backed up. Restarting %s and watching its first check (up to %d seconds)..." % (unit, WAIT), flush=True)
    try:
        restart(unit)
        # Read again: the old version may have finished one last check while stopping.
        s, why = healthy((status() or now).get("last_success"))
    except (subprocess.CalledProcessError, KeyboardInterrupt) as e:
        s, why = None, str(e) or "stopped early"
    if s:
        print("\nDone. Your Pi now checks every %d seconds. Last check worked at %s." % (s.get("poll_interval_seconds", 0), s["last_success"]))
        return
    replace_with(BACKUP)
    restart(unit)
    os.remove(BACKUP)
    stop("That didn't run cleanly (%s), so your old version has been put back." % why)


if __name__ == "__main__":
    main()
