#!/usr/bin/env python3
"""Updates the Merc UK Squad View server.

1. Notices new matches sooner: asks PUBG for up to 10 players in one request.
2. Clan leaderboard: checks every clan member's own games, and counts ranked as well as
   normal full-squad games. Clan games are never posted to match stats or Twitch.

Run with one word:  new      count games from now on
                    catchup  also add this month's missed games PUBG still has
                    mvp      MVP goes to the best player in the whole squad, if they're in the clan
                             (needs new or catchup first; also corrects the current month)
                    undo     put the original program back
It backs up first, and restores the old version by itself if the new one doesn't run cleanly.
"""
import json, os, re, shutil, subprocess, sys, time, urllib.request

ROOT = os.environ.get("MERC_ROOT", "/opt/merc-uk-squad-view")
FILE = ROOT + "/server/index.cjs"
BACKUP = FILE + ".backup-before-clan-games"
STATUS = os.environ.get("MERC_STATUS", "http://127.0.0.1:3500/api/status")
WAIT = int(os.environ.get("MERC_WAIT", "150"))
MARK = "// merc-faster-checks v1"
CLAN_MARK = "// merc-clan-games v1"
MVP_MARK = "// merc-squad-mvp v1"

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


CLAN = CLAN_MARK + r"""
const CLAN_SINCE = '@SINCE@';
const CLAN_CATCH_UP = @CATCHUP@;
const CLAN_STATE_FILE = path.join(DATA_DIR, 'clan-checks.json');
const CLAN_MATCHES_PER_CHECK = 10;
const clanFetchFailures = new Map();

// Leaderboard rule: normal or ranked only. Ranked used to be left out, so older ranked games need catch-up.
function countsForLeaderboard(match) {
  const type = matchGameType(match);
  if (type === 'normal') return true;
  return type === 'competitive' && (CLAN_CATCH_UP || Date.parse(match.match_date || '') >= Date.parse(CLAN_SINCE));
}

// The same record the followed-player check makes, for one chosen match.
function clanMatchRecord(match, player, gamertag) {
  const attrs = match.data?.attributes || {};
  const included = match.included || [];
  const byId = new Map(included.filter(x => x.type === 'participant').map(x => [x.id, x]));
  const me = [...byId.values()].find(x => x.attributes?.stats?.playerId === player.id);
  const ids = roster => (roster.relationships?.participants?.data || []).map(p => p.id);
  const roster = me && included.find(x => x.type === 'roster' && ids(x).includes(me.id));
  if (!roster || !attrs.createdAt) return null;
  return {
    match_id: match.data.id, match_date: attrs.createdAt,
    map_name: MAP_NAMES[attrs.mapName] || attrs.mapName || 'Unknown',
    game_mode: attrs.gameMode || 'Unknown', match_type: attrs.matchType || 'unknown',
    game_type: { airoyale: 'casual', official: 'normal' }[attrs.matchType] || 'unknown',
    players: ids(roster).map(id => byId.get(id)?.attributes?.stats).filter(Boolean).map(s => ({
      name: s.name || 'Unknown', kills: Number(s.kills || 0), damage: Math.round(Number(s.damageDealt || 0)),
      assists: Number(s.assists || 0), knocks: Number(s.DBNOs || 0), headshot_kills: Number(s.headshotKills || 0),
      longest_kill: Math.round(Number(s.longestKill || 0)), survival_time: Math.round(Number(s.timeSurvived || 0)),
      revives: Number(s.revives || 0), win_place: Number(s.winPlace || 0), is_me: s.playerId === player.id
    })),
    team_place: Number(roster.attributes?.stats?.rank || 0),
    tracked_player: gamertag, tracked_account_id: player.id, fetched_at: new Date().toISOString()
  };
}

// Adds records to the leaderboard only: no match history, match stats post or Twitch message.
function countClanRecords(records) {
  const lb = getLeaderboard();
  let counted = 0;
  for (const record of records) {
    if ((lb.months[monthKey(record.match_date)]?.legacy_match_ids || []).includes(record.match_id)) continue;
    archiveFullSquadMatch(record);
    if (processLeaderboardMatch(record, lb).counted) counted += 1;
  }
  return counted;
}

async function clanLeaderboardCycle(apiKey) {
  const report = { at: new Date().toISOString(), members: 0, waiting: 0, counted: 0, not_found: [], error: null };
  try {
    const board = getLeaderboard();
    if (!board.enabled) return;
    const members = board.members.filter(m => m.enabled !== false && String(m.gamertag || '').trim());
    const setup = CLAN_SINCE + (CLAN_CATCH_UP ? ' catchup' : ' new');
    let state = readJson(CLAN_STATE_FILE, {});
    if (state.setup !== setup) {
      state = { setup, seen: [], known: [], catch_up: CLAN_CATCH_UP ? members.map(m => playerLookupKey(m.gamertag)) : [] };
      if (CLAN_CATCH_UP) report.counted += countClanRecords(readJson(LEADERBOARD_ARCHIVE_FILE, []).slice().reverse());
    }
    const seen = new Set(state.seen), known = new Set(state.known);
    const listed = new Set(), queue = new Map();
    for (const { gamertag } of members) {
      const key = playerLookupKey(gamertag);
      let player = null;
      try { player = await findPlayer(gamertag, apiKey); }
      catch (e) { if (!/PUBG API error 404/.test(e.message)) throw e; }
      if (!player) { report.not_found.push(gamertag); continue; }
      report.members += 1;
      const ids = (player.relationships?.matches?.data || []).map(x => x.id);
      // Someone new on the list starts from now, unless they were here when catch-up was chosen.
      const skipOld = !known.has(key) && !state.catch_up.includes(key);
      known.add(key);
      ids.forEach((id, place) => {
        listed.add(id);
        if (skipOld && !queue.has(id)) seen.add(id);
        if (!seen.has(id) && place < (queue.get(id)?.place ?? Infinity)) queue.set(id, { id, place, player, gamertag });
      });
    }
    // Newest games first, a few at a time, so catching up never holds up new ones.
    const work = [...queue.values()].sort((a, b) => a.place - b.place);
    const records = [];
    for (const { id, player, gamertag } of work.slice(0, CLAN_MATCHES_PER_CHECK)) {
      try {
        const record = clanMatchRecord(await getMatch(id, apiKey), player, gamertag);
        if (record && (CLAN_CATCH_UP || Date.parse(record.match_date) >= Date.parse(CLAN_SINCE))) records.push(record);
        seen.add(id);
      } catch (e) {
        const tries = (clanFetchFailures.get(id) || 0) + 1;
        clanFetchFailures.set(id, tries);
        if (tries >= 5) { seen.add(id); clanFetchFailures.delete(id); }
      }
    }
    if (records.length) report.counted += countClanRecords(records);
    report.waiting = work.filter(x => !seen.has(x.id)).length;
    state.seen = [...seen].filter(id => listed.has(id) || report.not_found.length);
    state.known = [...known];
    writeJson(CLAN_STATE_FILE, state);
    if (report.counted) await updateDiscordLeaderboard(getLeaderboard()).catch(e => console.error('[Leaderboard Discord]', e.message));
  } catch (e) {
    console.error('[CLAN]', e.message);
    report.error = e.message;
  }
  setState({ clan_check: report });
}
"""


MVP = MVP_MARK + r"""
// The best score of all 4 players wins the MVP, and it only counts if they're a clan member.
function leaderboardMvp(match, eligible) {
  const best = calculateMatchMvp(match);
  return best && eligible.has(String(best.name || '').trim().toLowerCase()) ? best : null;
}

// Corrects MVPs already given out this month. Matches whose details weren't kept stay as they are.
async function applySquadMvpRule() {
  const lb = getLeaderboard();
  const month = lb.months[lb.current_month];
  if (!month || month.mvp_rule === 'squad') return;
  const eligible = leaderboardMembers(lb);
  const details = new Map(readJson(LEADERBOARD_ARCHIVE_FILE, []).map(m => [m.match_id, m]));
  const result = { month: lb.current_month, checked: 0, removed: 0, no_details: (month.legacy_match_ids || []).length };
  const row = name => month.stats[String(name || '').trim().toLowerCase()];
  for (const [id, saved] of Object.entries(month.matches)) {
    const match = details.get(id);
    if (!match) { result.no_details += 1; continue; }
    result.checked += 1;
    const before = saved.mvp ? String(saved.mvp).trim() : null;
    const best = leaderboardMvp(match, eligible);
    const after = best ? String(best.name).trim() : null;
    if (String(before).toLowerCase() === String(after).toLowerCase()) continue;
    if (before && row(before)) row(before).mvps = Math.max(0, Number(row(before).mvps || 0) - 1);
    if (after && row(after)) row(after).mvps = Number(row(after).mvps || 0) + 1;
    if (!after) result.removed += 1;
    saved.mvp = after;
  }
  month.mvp_rule = 'squad';
  month.updated_at = new Date().toISOString();
  writeJson(LEADERBOARD_FILE, lb);
  setState({ mvp_rule: result });
  await updateDiscordLeaderboard(lb).catch(e => console.error('[Leaderboard Discord]', e.message));
}
"""


def stop(message):
    print("\n" + message)
    sys.exit(1)


def patch_fast(text):
    """Part 1. Returns None if the program isn't laid out as expected."""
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


def function(text, name):
    """Finds a top-level function: (start, end), or None."""
    m = list(re.finditer(r"^(?:async )?function %s\(" % name, text, re.M))
    end = text.find("\n}", m[0].start()) if len(m) == 1 else -1
    return (m[0].start(), end + 2) if end > 0 else None


def patch_clan(text, since, catchup):
    """Part 2. Returns None if the program isn't laid out as expected."""
    needed = ["matchGameType", "getLeaderboard", "updateDiscordLeaderboard", "calculateMatchMvp"]
    if not all(function(text, n) for n in needed) or not all(re.search(r"\b%s\b" % n, text) for n in
            ["monthKey", "MAP_NAMES", "DATA_DIR", "LEADERBOARD_ARCHIVE_FILE", "readJson", "writeJson", "setState"]):
        return None
    for name in ["processLeaderboardMatch", "rebuildLeaderboardMonth", "archiveFullSquadMatch"]:
        at = function(text, name)
        if not at or text[at[0]:at[1]].count("isCompetitiveMatch(") != 1:
            return None
        text = text[:at[0]] + text[at[0]:at[1]].replace("isCompetitiveMatch(", "countsForLeaderboard(") + text[at[1]:]
    at = function(text, "isFullSquad")
    if not at or at[1] - at[0] > 400:
        return None
    text = text[:at[0]] + """function isFullSquad(match) {
  return /^squad(-fpp)?$/i.test(String(match?.game_mode || '')) && Array.isArray(match?.players) && match.players.length === 4;
}""" + text[at[1]:]
    at = function(text, "engineCycle")
    if not at or text[at[0]:at[1]].count("reconcileStreamSessionMatches();") != 1:
        return None
    cycle = text[at[0]:at[1]].replace("reconcileStreamSessionMatches();", "reconcileStreamSessionMatches();\n    await clanLeaderboardCycle(c.pubg_api_key);")
    clan = CLAN.replace("@SINCE@", since).replace("@CATCHUP@", "true" if catchup else "false")
    return text[:at[0]] + clan + "\n" + cycle + text[at[1]:]


def patch_mvp(text):
    """Part 3. Returns None if the program isn't laid out as expected."""
    old = r"calculateMatchMvp\(\s*match\s*,\s*eligible\s*\)"
    for name, least in [("processLeaderboardMatch", 1), ("rebuildLeaderboardMonth", 1)]:
        at = function(text, name)
        if not at:
            return None
        body, n = re.subn(old, "leaderboardMvp(match, eligible)", text[at[0]:at[1]])
        if n < least:
            return None
        text = text[:at[0]] + body + text[at[1]:]
    if re.search(old, text) or not function(text, "leaderboardMembers"):
        return None
    for a, b in [
        ("    if (!board.enabled) return;\n", "    if (!board.enabled) return;\n    await applySquadMvpRule();\n"),
        # A failed name is only remembered for that exact spelling, capitals included.
        ("{ player: player || null, cachedAt }", "{ player: player || null, name: String(name), cachedAt }"),
        ("const fresh = entry => !!entry &&", "const fresh = (entry, name = gamertag) => !!entry && (entry.player || entry.name === String(name).trim()) &&"),
        ("!fresh(playerLookupCache.get(key))", "!fresh(playerLookupCache.get(key), p.gamertag)"),
        (CLAN_MARK, MVP + "\n" + CLAN_MARK),
    ]:
        if text.count(a) != 1:
            return None
        text = text.replace(a, b)
    return text


def set_mode(text, since, catchup):
    """Switches an already updated program between new and catchup."""
    text = re.sub(r"const CLAN_SINCE = '[^']*';", "const CLAN_SINCE = '%s';" % since, text)
    return re.sub(r"const CLAN_CATCH_UP = \w+;", "const CLAN_CATCH_UP = %s;" % ("true" if catchup else "false"), text)


def patch(text, catchup=False, since=None):
    since = since or time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    if catchup is None:
        return patch_mvp(text)
    if CLAN_MARK in text:
        return set_mode(text, since, catchup)
    if MARK not in text:
        text = patch_fast(text)
    return text and patch_clan(text, since, catchup)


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
        clan = (s or {}).get("clan_check") or {}
        if s and s.get("last_success") and s["last_success"] != before[0] and clan.get("at") and clan["at"] != before[1] and not clan["error"]:
            return s, None
    clan = (s or {}).get("clan_check") or {}
    return None, clan.get("error") or (s or {}).get("last_error") or ("no successful check yet" if s else "the server isn't answering")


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
    catchup = "catchup" in sys.argv
    if "mvp" in sys.argv:
        if CLAN_MARK not in text:
            stop("Run this with new or catchup first. Nothing was changed.")
        if MVP_MARK in text:
            print("Already updated. Nothing to do.")
            return
        catchup = None
    elif not catchup and "new" not in sys.argv:
        stop("Add the word new, catchup or mvp to the end of the command. Nothing was changed.")
    elif "const CLAN_CATCH_UP = %s;" % ("true" if catchup else "false") in text:
        print("Already updated. Nothing to do.")
        return
    new = patch(text, catchup)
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
        previous = FILE + ".previous"
        shutil.copy2(FILE, previous)
        if not os.path.exists(BACKUP):
            shutil.copy2(FILE, BACKUP)
        # Keep the scores as they were too.
        saved = ROOT + "/data-backup/before-clan-games-" + time.strftime("%Y%m%d-%H%M%S")
        shutil.copytree(ROOT + "/data", saved)
        replace_with(draft)
    finally:
        if os.path.exists(draft):
            os.remove(draft)
    print("Updated and backed up. Restarting %s and watching its first check (up to %d seconds)..." % (unit, WAIT), flush=True)
    try:
        restart(unit)
        # Read again: the old version may have finished one last check while stopping.
        s, why = healthy([(status() or now).get("last_success"), ((status() or now).get("clan_check") or {}).get("at")])
    except (subprocess.CalledProcessError, KeyboardInterrupt) as e:
        s, why = None, str(e) or "stopped early"
    if s:
        os.remove(previous)
        c = s["clan_check"]
        print("\nDone. Your Pi now checks every %d seconds." % s.get("poll_interval_seconds", 0))
        print("Clan members found: %d. Games added so far: %d. Games still to look through: %d." % (c["members"], c["counted"], c["waiting"]))
        m = s.get("mvp_rule")
        if m:
            print("MVPs: checked %d games this month and took back %d. Left alone because details weren't kept: %d." % (m["checked"], m["removed"], m["no_details"]))
        if c["not_found"]:
            print("PUBG doesn't recognise: %s. Check how these are spelled." % ", ".join(c["not_found"]))
        return
    replace_with(previous)
    if open(BACKUP, "rb").read() == open(previous, "rb").read():
        os.remove(BACKUP)
    os.remove(previous)
    restart(unit)
    stop("That didn't run cleanly (%s), so your old version has been put back." % why)


if __name__ == "__main__":
    main()
