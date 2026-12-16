"""Rift Ledger Companion: loopback-only dashboard, SQLite, read-only Riot and LCU APIs."""
from __future__ import annotations
import base64, ctypes, hashlib, http.client, http.cookies, json, os, re, secrets, sqlite3, ssl, sys, threading, time, urllib.error, urllib.parse, urllib.request, webbrowser
from pathlib import Path
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from contextlib import closing
from collections import defaultdict

ROOT = Path(__file__).resolve().parent
DATA = Path(os.environ.get("LOCALAPPDATA", str(Path.home() / ".local/share"))) / "RiftLedger"
PORT = 52417
HOST = f"127.0.0.1:{PORT}"
SESSION = secrets.token_urlsafe(32)
LAUNCH = secrets.token_urlsafe(32)
REGIONS = {"sg2":("sea","asia"),"vn2":("sea","asia"),"tw2":("sea","asia"),"oc1":("sea","asia"),"euw1":("europe","europe"),"eun1":("europe","europe"),"me1":("europe","europe"),"jp1":("asia","asia"),"kr":("asia","asia"),"na1":("americas","americas"),"br1":("americas","americas"),"la1":("americas","americas"),"la2":("americas","americas"),"tr1":("europe","europe")}
TIERS = ["IRON","BRONZE","SILVER","GOLD","PLATINUM","EMERALD","DIAMOND","MASTER","GRANDMASTER","CHALLENGER"]
DIVS = ["IV","III","II","I"]
API_LOCK = threading.Lock(); SYNC_LOCK = threading.Lock(); DB_LOCK = threading.RLock(); COLLECTION_LOCK = threading.Lock()
LAST_CALL=0.; COOLDOWN=0.; CHAMP_NAMES={}
def now(): return int(time.time()*1000)
def valid_id(v): return isinstance(v,str) and bool(re.fullmatch(r"[A-Za-z0-9_-]{1,80}",v))
def encode(v): return urllib.parse.quote(str(v),safe="")
def dump(v): return json.dumps(v,ensure_ascii=False,separators=(",",":"))
def db():
    DATA.mkdir(parents=True,exist_ok=True)
    c=sqlite3.connect(DATA/"ledger.sqlite3",timeout=15)
    c.row_factory=sqlite3.Row
    c.execute("PRAGMA journal_mode=WAL")
    c.executescript("""CREATE TABLE IF NOT EXISTS account(id TEXT PRIMARY KEY,payload TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS notes(id TEXT PRIMARY KEY,note TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS inventory(id TEXT PRIMARY KEY,payload TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS settings(k TEXT PRIMARY KEY,v TEXT NOT NULL);""")
    return c
def records(table):
    assert table in ("account","inventory","notes")
    with DB_LOCK, closing(db()) as c:
        return {r["id"]:json.loads(r["payload"]) if table!="notes" else r["note"] for r in c.execute(f"SELECT * FROM {table}")}
def set_record(table,id,value):
    assert table in ("account","inventory","notes")
    col="note" if table=="notes" else "payload"
    with DB_LOCK, closing(db()) as c, c:
        c.execute(f"INSERT INTO {table}(id,{col}) VALUES(?,?) ON CONFLICT(id) DO UPDATE SET {col}=excluded.{col}",(id,value if table=="notes" else dump(value)))
def get_setting(k,default=""):
    with DB_LOCK, closing(db()) as c:
        row=c.execute("SELECT v FROM settings WHERE k=?",(k,)).fetchone()
        return row["v"] if row else default
def set_setting(k,v):
    with DB_LOCK, closing(db()) as c,c:
        c.execute("INSERT INTO settings VALUES(?,?) ON CONFLICT(k) DO UPDATE SET v=excluded.v",(k,v))

# Windows user-bound DPAPI, not game process memory. Never write credentials in SQLite or source.
def dpapi(data, decrypt=False):
    if sys.platform!="win32": raise RuntimeError("Credential storage requires Windows DPAPI.")
    from ctypes import wintypes
    class Blob(ctypes.Structure):
        _fields_=[("cbData",wintypes.DWORD),("pbData",ctypes.POINTER(ctypes.c_ubyte))]
    src=ctypes.create_string_buffer(data); inp=Blob(len(data),ctypes.cast(src,ctypes.POINTER(ctypes.c_ubyte))); out=Blob()
    crypt=ctypes.windll.crypt32
    if decrypt: ok=crypt.CryptUnprotectData(ctypes.byref(inp),None,None,None,None,1,ctypes.byref(out))
    else: ok=crypt.CryptProtectData(ctypes.byref(inp),"Rift Ledger",None,None,None,1,ctypes.byref(out))
    if not ok: raise ctypes.WinError()
    try: return ctypes.string_at(out.pbData,out.cbData)
    finally:
        free=ctypes.windll.kernel32.LocalFree
        free.argtypes=[ctypes.c_void_p];free.restype=ctypes.c_void_p
        free(ctypes.cast(out.pbData,ctypes.c_void_p))
def read_vault():
    p=DATA/"credentials.dpapi"
    if not p.exists(): return {"key":"","logins":{}}
    return json.loads(dpapi(p.read_bytes(),True))
def save_vault(v):
    DATA.mkdir(parents=True,exist_ok=True)
    p=DATA/"credentials.dpapi"; temp=p.with_suffix(".tmp")
    temp.write_bytes(dpapi(dump(v).encode()));os.replace(temp,p)
def api_key(): return os.environ.get("RIOT_API_KEY") or read_vault().get("key","")
class APIError(Exception):
    def __init__(self,message,status=400): super().__init__(message); self.status=status
def riot(host,path,key):
    global LAST_CALL,COOLDOWN
    if host not in set(REGIONS)|{x for p in REGIONS.values() for x in p}: raise APIError("Unsupported server")
    if not key: raise APIError("No Riot key configured",401)
    with API_LOCK:
        if time.monotonic()<COOLDOWN: raise APIError("Riot rate limit; wait before retrying.",429)
        # Conservatively below common development-key limits; respect Retry-After.
        time.sleep(max(0,1.3-(time.monotonic()-LAST_CALL)));LAST_CALL=time.monotonic()
        req=urllib.request.Request(f"https://{host}.api.riotgames.com{path}",headers={"X-Riot-Token":key,"Accept":"application/json"})
        try:
            with urllib.request.urlopen(req,timeout=20) as f: return json.load(f)
        except urllib.error.HTTPError as e:
            if e.code==429:
                try: wait=max(10,int(e.headers.get("Retry-After","120")))
                except ValueError: wait=120
                COOLDOWN=time.monotonic()+wait
            raise APIError({401:"Riot rejected key",403:"Riot key invalid or expired",404:"Account not found; verify Riot ID and server",429:"Riot rate limit reached"}.get(e.code,f"Riot HTTP {e.code}"),e.code) from None
        except (OSError,ValueError): raise APIError("Riot request or response failed",503) from None
def rank_of(x):
    if not x:return None
    return dict(tier=x["tier"],division=x["rank"],lp=x["leaguePoints"],w=x["wins"],l=x["losses"])
def rank_num(r):
    t=TIERS.index(r["tier"]); return t*400+(DIVS.index(r["division"])*100 if t<7 else 0)+r["lp"]
def merge_games(old,new):
    return sorted({g["id"]:g for g in old+new if isinstance(g,dict) and isinstance(g.get("id"),str)}.values(),key=lambda g:g.get("time",0),reverse=True)[:30]
def observe(old,new,events,history):
    """Conservative single-match attribution. Multi-game, reset, remake or missing match ID = unknown."""
    events=list(events); history=list(history); before=old.get("rank"); after=new.get("rank")
    if after and (not history or history[-1].get("rank")!=after):
        history.append({"time":new["updated"],"rank":after})
    if before and after:
        dw=after["w"]-before["w"];dl=after["l"]-before["l"]
        fresh=[g for g in new.get("games",[]) if g["id"] not in {x["id"] for x in old.get("games",[])} and not g.get("remake")]
        if (dw,dl) in [(1,0),(0,1)] and len(fresh)==1 and old.get("games") and fresh[0].get("win")==bool(dw):
            delta=rank_num(after)-rank_num(before)
            # Master+ transitions do not share the usual 400-point rank scale.
            compatible = (TIERS.index(before["tier"])<7 and TIERS.index(after["tier"])<7) or before["tier"]==after["tier"]
            if compatible and 0<abs(delta)<=75 and (delta>0)==bool(dw):
                if not any(e.get("matchId")==fresh[0]["id"] for e in events):
                    events.append({"time":new["updated"],"delta":delta,"source":"snapshot","matchId":fresh[0]["id"]})
    return events[-300:],history[-300:]
def fetch_stats(a,key,detail=False):
    if a["platform"] not in REGIONS: raise APIError("This server is not supported by the public API.")
    match_host,account_host=REGIONS[a["platform"]]
    p=a.get("puuid")
    if p: acct=riot(account_host,"/riot/account/v1/accounts/by-puuid/"+encode(p),key)
    else:
        if "#" not in a["riot"]: raise APIError("Full Riot ID including #tag is required")
        name,tag=a["riot"].rsplit("#",1)
        acct=riot(account_host,f"/riot/account/v1/accounts/by-riot-id/{encode(name)}/{encode(tag)}",key)
    p=acct["puuid"];summoner=riot(a["platform"],"/lol/summoner/v4/summoners/by-puuid/"+encode(p),key)
    try: leagues=riot(a["platform"],"/lol/league/v4/entries/by-puuid/"+encode(p),key)
    except APIError as e:
        if e.status!=404 or not summoner.get("id"): raise
        leagues=riot(a["platform"],"/lol/league/v4/entries/by-summoner/"+encode(summoner["id"]),key)
    ranks={l["queueType"]:rank_of(l) for l in leagues}
    old={g["id"]:g for g in a.get("games",[])}; games=[];match_error=None
    try:
        ids=riot(match_host,f"/lol/match/v5/matches/by-puuid/{encode(p)}/ids?queue=420&start=0&count={20 if detail else 10}",key)
        for mid in ids:
            if mid in old: games.append(old[mid]);continue
            try:
                m=riot(match_host,"/lol/match/v5/matches/"+encode(mid),key)["info"];me=next((x for x in m["participants"] if x["puuid"]==p),None)
                if me: games.append(dict(id=mid,champ=me["championName"],win=me["win"],k=me["kills"],d=me["deaths"],a=me["assists"],cs=me.get("totalMinionsKilled",0)+me.get("neutralMinionsKilled",0),duration=m["gameDuration"],time=m.get("gameEndTimestamp",m.get("gameStartTimestamp",0)),role=me.get("teamPosition",""),remake=bool(me.get("gameEndedInEarlySurrender")) or m["gameDuration"]<300))
            except APIError as e:
                match_error=str(e)
                if e.status in (401,403,429):break
    except APIError as e:match_error=str(e)
    result=dict(puuid=p,riot=acct["gameName"]+"#"+acct["tagLine"],level=summoner.get("summonerLevel"),rank=ranks.get("RANKED_SOLO_5x5"),flex=ranks.get("RANKED_FLEX_SR"),games=merge_games(list(old.values()),games),updated=now(),matchError=match_error)
    result["events"],result["history"]=observe(a,result,a.get("events",[]),a.get("history",[]))
    return result
def sync_account(id,detail=False,force=False):
    with SYNC_LOCK:
        a=records("account").get(id)
        if not a:raise APIError("Account not found",404)
        if not force and not detail and a.get("updated",0)>now()-60000: return a
        result=fetch_stats(a,api_key(),detail)
        # Re-read in case a note, manual LP or label edit happened while HTTP was running.
        cur=records("account").get(id)
        if not cur or cur["platform"]!=a["platform"] or cur.get("puuid")!=a.get("puuid") or cur["riot"]!=a["riot"]:raise APIError("Account changed during refresh; retry")
        combined={**cur,**result}
        combined["events"]=result["events"]+[x for x in cur.get("events",[]) if x not in a.get("events",[]) and x not in result["events"]]
        set_record("account",id,combined);return combined
def limit_text(x,n=150): return str(x or "")[:n]
def normalize_account(a):
    if not isinstance(a,dict) or not valid_id(a.get("id")) or not isinstance(a.get("riot"),str) or not a["riot"] or len(a["riot"])>150 or a.get("platform") not in set(REGIONS)|{"pbe1"}:raise APIError("Invalid roster record")
    return {k:v for k,v in a.items() if k in {"id","riot","platform","label","puuid","level","rank","flex","games","events","history","updated","matchError"}}
def import_setup(data):
    if data.get("format")!="rift-ledger-desktop-v1" or not isinstance(data.get("accounts"),list):raise APIError("Choose a Rift Ledger desktop export file.")
    vals=[normalize_account(a) for a in data["accounts"]]
    v=read_vault(); key=data.get("key","")
    if isinstance(key,str) and re.fullmatch(r"RGAPI-[A-Za-z0-9-]{15,150}",key):v["key"]=key
    logins=data.get("logins",{});v["logins"].update({k:{"username":x["username"],"password":x["password"]} for k,x in logins.items() if valid_id(k) and isinstance(x,dict) and isinstance(x.get("username"),str) and isinstance(x.get("password"),str)})
    save_vault(v)
    for a in vals:
        old=records("account").get(a["id"])
        if old and old.get("updated",0)>a.get("updated",0):a=old
        set_record("account",a["id"],a)
    for i,n in data.get("notes",{}).items():
        if valid_id(i) and isinstance(n,str):set_record("notes",i,n[:2000])
    return len(vals)

def lock_path():
    configured=get_setting("lockfile")
    choices=([Path(configured)] if configured else [])+[Path(d+":/Riot Games/League of Legends/lockfile") for d in "CDEFG"]
    for p in choices:
        if p.is_file():return p
    raise APIError("League client lockfile not found. Open League and set the path in Collection settings.")
class LocalClient:
    """Only HTTPS GET to loopback; no process reads, no injected code, no client writes."""
    def __init__(self,path):
        try: name,pid,port,token,protocol=Path(path).read_text().strip().split(":")
        except (ValueError,OSError):raise APIError("Invalid or closed League lockfile.")
        if name.lower() not in {"leagueclient","leagueclientux"} or protocol!="https" or not port.isdigit() or not 1<=int(port)<=65535 or not token:raise APIError("Invalid League lockfile.")
        self.port=int(port);self.auth="Basic "+base64.b64encode(("riot:"+token).encode()).decode()
        # Riot permits self-signed local client TLS. No proxy, redirects or remote requests.
        self.ctx=ssl._create_unverified_context()
    def get(self,path):
        if not path.startswith("/lol-"):raise APIError("Invalid local endpoint")
        c=http.client.HTTPSConnection("127.0.0.1",self.port,context=self.ctx,timeout=10)
        try:
            c.request("GET",path,headers={"Authorization":self.auth,"Accept":"application/json"})
            with c.getresponse() as f:
                if f.status!=200:raise APIError(f"Local client endpoint unavailable (HTTP {f.status})",f.status)
                return json.load(f)
        except (OSError,ValueError):raise APIError("League client not reachable or not signed in.")
        finally:c.close()
def owned(x):
    # Do not interpret rental, free-to-play or a present chroma as purchased.
    if not isinstance(x,dict):return False
    o=x.get("ownership",{})
    if not isinstance(o,dict):o={}
    if isinstance(o.get("rental"),dict) and o["rental"].get("rented"):return False
    return o.get("owned") is True or x.get("owned") is True
def ownership_known(x):
    return isinstance(x,dict) and (isinstance(x.get("owned"),bool) or isinstance(x.get("ownership"),dict) and isinstance(x["ownership"].get("owned"),bool))
def numeric(v):
    try:return int(v)
    except (TypeError,ValueError):return 0
def local_identity(me):
    return (str(me.get("gameName") or me.get("displayName") or "")+"#"+str(me.get("tagLine") or "")).rstrip("#")
def resolve_account(me,all_accounts):
    puuid=me.get("puuid"); riotid=local_identity(me).casefold()
    matches=[a for a in all_accounts.values() if (puuid and a.get("puuid")==puuid)]
    if len(matches)==1:return matches[0]
    if "#" in riotid:
        matches=[a for a in all_accounts.values() if a["riot"].casefold()==riotid and (not a.get("puuid") or a.get("puuid")==puuid)]
        if len(matches)==1:return matches[0]
    raise APIError("Logged-in Riot ID doesn't uniquely match the roster. Edit or link the matching account first.")
def collect_inventory(client,me):
    summoner=numeric(me.get("summonerId"))
    if summoner<=0:raise APIError("Client has no signed-in summoner.")
    base=f"/lol-champions/v1/inventories/{summoner}/champions"
    champs=client.get(base)
    if not isinstance(champs,list) or not champs:raise APIError("Collection is not ready.")
    skins=[];warn=[];chroma_fail=0; skin_known=0
    for ch in champs:
        if not isinstance(ch,dict):continue
        cid=numeric(ch.get("id")); name=limit_text(ch.get("name") or ch.get("alias")); alias=limit_text(ch.get("alias") or name)
        if not cid:continue
        raw=ch.get("skins")
        if not isinstance(raw,list):
            try:raw=client.get(f"{base}/{cid}/skins")
            except APIError:warn.append(name);continue
        if not isinstance(raw,list):warn.append(name);continue
        for s in raw:
            if not isinstance(s,dict):continue
            sid=numeric(s.get("id") or s.get("skinId"))
            if not sid or s.get("isBase") or sid==cid*1000:continue
            if ownership_known(s):skin_known+=1
            else:warn.append(name)
            if not owned(s):continue
            chromas=s.get("chromas");known=isinstance(chromas,list) and all(ownership_known(c) for c in chromas)
            if s.get("hasChromas") is False and chromas is None:chromas=[];known=True
            if s.get("hasChromas") or isinstance(chromas,list) and chromas or not isinstance(chromas,list):
                if not known or not chromas:
                    try:
                        chromas=client.get(f"{base}/{cid}/skins/{sid}/chromas")
                        known=isinstance(chromas,list) and all(ownership_known(c) for c in chromas)
                    except APIError:known=False
            if not known:chroma_fail+=1
            included=[dict(id=numeric(c.get("id") or c.get("chromaId")),name=limit_text(c.get("name") or c.get("displayName") or f"Chroma {c.get('id','')}"),colors=[v for v in (c.get("colors") or []) if isinstance(v,str) and re.fullmatch(r"#[0-9a-fA-F]{6}",v)]) for c in (chromas if isinstance(chromas,list) else []) if owned(c)]
            skins.append(dict(id=sid,champion=name,alias=alias,name=limit_text(s.get("name") or s.get("displayName") or f"Skin {sid}"),chromas=included,chromaKnown=known))
    if not skin_known:raise APIError("No reliable owned-skin flags found; previous collection preserved.")
    return {"updated":now(),"riot":local_identity(me),"skins":skins,"partial":bool(warn),"unavailableChampions":sorted(set(warn)),"unknownChromas":chroma_fail}
def sync_inventory():
    if not COLLECTION_LOCK.acquire(False):raise APIError("Collection sync already running.")
    try:
        client=LocalClient(lock_path()); me=client.get("/lol-summoner/v1/current-summoner")
        a=resolve_account(me,records("account"))
        out=collect_inventory(client,me)
        again=client.get("/lol-summoner/v1/current-summoner")
        if again.get("summonerId")!=me.get("summonerId") or again.get("puuid")!=me.get("puuid"):raise APIError("Account changed during sync. Collection not saved.")
        old=records("inventory").get(a["id"])
        if old:
            # Missing data must never overwrite a successful previous snapshot.
            saved={s["id"]:s for s in old.get("skins",[])}
            if out["partial"]:
                out["skins"]=list({**saved,**{s["id"]:s for s in out["skins"]}}.values())
            for s in out["skins"]:
                if not s.get("chromaKnown") and s["id"] in saved:
                    s["chromas"]=saved[s["id"]].get("chromas",[])
        if me.get("puuid") and not a.get("puuid"):
            a["puuid"]=me["puuid"];a["riot"]=local_identity(me);set_record("account",a["id"],a)
        set_record("inventory",a["id"],out);return {"id":a["id"],"inventory":out}
    finally:COLLECTION_LOCK.release()


def local_rank(r):
    if not isinstance(r,dict):raise APIError("Local queue rank unavailable.")
    tier=r.get("tier")
    if not tier or tier in ("NONE","UNRANKED"):return None
    division=r.get("division") or r.get("rank")
    if tier not in TIERS or (tier not in TIERS[7:] and division not in DIVS):raise APIError("Unexpected local rank format.")
    if any(type(r.get(k)) is not int or r[k]<0 for k in ("leaguePoints","wins","losses")):raise APIError("Unexpected local ranked counters.")
    return dict(tier=tier,division=division or "I",lp=r["leaguePoints"],w=r["wins"],l=r["losses"])
def local_matches(client,me,platform):
    raw=client.get("/lol-match-history/v1/products/lol/current-summoner/matches?begIndex=0&endIndex=20")
    games=raw.get("games",{});games=games.get("games",[]) if isinstance(games,dict) else games
    if not isinstance(games,list):raise APIError("Unexpected local match format.")
    out=[];summoner=numeric(me.get("summonerId"));puuid=me.get("puuid")
    if not CHAMP_NAMES:
        try:
            summary=client.get("/lol-game-data/assets/v1/champion-summary.json")
            CHAMP_NAMES.update({numeric(c.get("id")):c.get("alias") or c.get("name") for c in summary if isinstance(c,dict) and c.get("id")})
        except Exception:pass
    for m in games:
        if m.get("queueId")!=420:continue
        match=numeric(m.get("gameId"));prefix=m.get("platformId") or platform.upper()
        if not match or not re.fullmatch(r"[A-Za-z0-9]+",str(prefix)):continue
        pid=None
        for identity in m.get("participantIdentities",[]):
            player=identity.get("player",{})
            if (puuid and player.get("puuid")==puuid) or (summoner and numeric(player.get("summonerId"))==summoner):pid=identity.get("participantId");break
        parts=m.get("participants",[])
        # Some client responses contain only the current player's participant.
        part=next((p for p in parts if pid is not None and p.get("participantId")==pid),None)
        if not part and len(parts)==1:part=parts[0]
        if not part:continue
        stat=part.get("stats",{}); duration=numeric(m.get("gameDuration"));t=numeric(m.get("gameCreation"))+duration*1000
        if not isinstance(stat.get("win"),bool) or not duration or not t:continue
        champ=part.get("championName") or CHAMP_NAMES.get(numeric(part.get("championId"))) or str(part.get("championId",""))
        out.append(dict(id=str(prefix).upper()+"_"+str(match),champ=champ,win=stat["win"],k=numeric(stat.get("kills")),d=numeric(stat.get("deaths")),a=numeric(stat.get("assists")),cs=numeric(stat.get("totalMinionsKilled"))+numeric(stat.get("neutralMinionsKilled")),duration=duration,time=t,role=part.get("timeline",{}).get("lane",""),remake=duration<300))
    return out
def active_rank_sync(client,me,a):
    # Only use recognized queue schemas. No estimates from an unknown response format.
    with SYNC_LOCK:
        a=records("account").get(a["id"])
        if not a:return
        q=client.get("/lol-ranked/v1/current-ranked-stats").get("queueMap")
        if not isinstance(q,dict) or "RANKED_SOLO_5x5" not in q:raise APIError("Local ranked data is not ready.")
        rank=local_rank(q["RANKED_SOLO_5x5"]);flex=local_rank(q["RANKED_FLEX_SR"]) if "RANKED_FLEX_SR" in q else a.get("flex")
        # Wait for the associated completed game before attributing LP.
        # Do not overwrite a recent baseline with lagging local rank counters.
        if a.get("rank") and rank and rank["w"]+rank["l"]<a["rank"]["w"]+a["rank"]["l"] and a.get("updated",0)>now()-3600000:return
        try:games=local_matches(client,me,a["platform"])
        except APIError:games=[]
        before=a.get("rank")
        if before and rank and (before["w"],before["l"])!=(rank["w"],rank["l"]) and not any(g["id"] not in {x["id"] for x in a.get("games",[])} for g in games):return
        # Prefer public match rows (complete champion names) when the same ID is present.
        merged=merge_games(games,a.get("games",[]))
        result={"rank":rank,"flex":flex,"games":merged,"level":me.get("summonerLevel",a.get("level")),"puuid":me.get("puuid") or a.get("puuid"),"riot":local_identity(me) or a["riot"],"updated":now()}
        result["events"],result["history"]=observe(a,result,a.get("events",[]),a.get("history",[]))
        if q["RANKED_SOLO_5x5"].get("isProvisional"):result["events"]=a.get("events",[])
        # Recheck identity after reads so a switch never writes to the wrong account.
        again=client.get("/lol-summoner/v1/current-summoner")
        if again.get("summonerId")!=me.get("summonerId") or again.get("puuid")!=me.get("puuid"):return
        cur=records("account").get(a["id"])
        if not cur or cur.get("riot")!=a.get("riot") or cur.get("platform")!=a.get("platform") or cur.get("puuid")!=a.get("puuid"):return
        result["events"] += [e for e in cur.get("events",[]) if e not in a.get("events",[]) and e not in result["events"]]
        set_record("account",a["id"],{**cur,**result})
def active_background():
    attempted=set()
    while True:
        try:
            client=LocalClient(lock_path());me=client.get("/lol-summoner/v1/current-summoner");a=resolve_account(me,records("account"))
            try:active_rank_sync(client,me,a)
            except Exception:pass
            phase=client.get("/lol-gameflow/v1/gameflow-phase")
            if phase in ("None","Lobby","EndOfGame","PreEndOfGame","WaitingForStats") and a["id"] not in attempted and a["id"] not in records("inventory"):
                attempted.add(a["id"])
                try:sync_inventory()
                except Exception:pass
        except Exception:pass
        time.sleep(20)

def background():
    # All-account polling persists observations even with dashboard closed while app runs.
    while True:
        try:
            if api_key():
                roster=records("account")
                # Active client first, then SEA, then other platforms.
                active=None
                try:active=resolve_account(LocalClient(lock_path()).get("/lol-summoner/v1/current-summoner"),roster)["id"]
                except Exception:pass
                for a in sorted(roster.values(),key=lambda a:(a["id"]!=active,a["platform"] not in ("sg2","vn2"))):
                    if a["platform"] not in REGIONS or not (a.get("puuid") or "#" in a["riot"]):continue
                    try:sync_account(a["id"],force=a["id"]==active)
                    except APIError as e:
                        if e.status in (401,403,429):break
                    except Exception:continue
        except Exception:pass
        time.sleep(120)

class Handler(BaseHTTPRequestHandler):
    def log_message(self,*args): pass  # Never log secrets or launcher token.
    def send(self,data,status=200,content_type="application/json",extra=None):
        if not isinstance(data,bytes):data=dump(data).encode()
        self.send_response(status);self.send_header("Content-Type",content_type);self.send_header("Cache-Control","no-store")
        self.send_header("X-Content-Type-Options","nosniff");self.send_header("Referrer-Policy","no-referrer");self.send_header("X-Frame-Options","DENY")
        self.send_header("Content-Security-Policy","default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; img-src 'self' data: https://ddragon.leagueoflegends.com; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
        self.send_header("Content-Length",str(len(data)))
        for k,v in (extra or {}).items():self.send_header(k,v)
        self.end_headers();self.wfile.write(data)
    def authenticated(self):
        try:
            jar=http.cookies.SimpleCookie(self.headers.get("Cookie",""))
            return secrets.compare_digest(jar["rift_auth"].value,SESSION)
        except (KeyError,http.cookies.CookieError):return False
    def body(self):
        try:
            size=int(self.headers.get("Content-Length",0))
            if size<0 or size>10*1024*1024:raise ValueError()
            value=json.loads(self.rfile.read(size))
            if not isinstance(value,dict):raise ValueError()
            return value
        except (ValueError,TypeError):raise APIError("Invalid request.")
    def do_GET(self):self.handle_request("GET")
    def do_POST(self):self.handle_request("POST")
    def handle_request(self,method):
        if self.headers.get("Host")!=HOST:return self.send({"error":"Invalid local host."},403)
        path=urllib.parse.urlsplit(self.path)
        if method=="GET" and path.path=="/launch":
            token=urllib.parse.parse_qs(path.query).get("token",[""])[0]
            if secrets.compare_digest(token,LAUNCH):return self.send(b"",303,"text/plain",{"Location":"/","Set-Cookie":f"rift_auth={SESSION}; Path=/; HttpOnly; SameSite=Strict"})
        if not self.authenticated():return self.send({"error":"Open the dashboard using Start-Rift-Ledger.bat."},401)
        if method=="POST" and (self.headers.get("Origin")!=f"http://{HOST}" or not self.headers.get("Content-Type","").startswith("application/json")):return self.send({"error":"Invalid request origin."},403)
        try:
            data=self.dispatch(path.path,method)
            if data is not None:self.send(data)
        except APIError as e:self.send({"error":str(e),"riotStatus":e.status},e.status if 400<=e.status<=599 else 400)
        except Exception as e:
            self.send({"error":"Local operation failed. Check Riot key, client and setup settings."},500)
    def dispatch(self,path,method):
        if method=="GET":
            if path=="/":
                roster=list(records("account").values())
                for a in roster:a["cached"]=bool(a.get("updated"))
                page=(ROOT/"dashboard.html").read_text(encoding="utf-8").replace("__SEED__",dump(roster).replace("<","\\u003c")).replace("__SERVER_KEY__",str(bool(api_key())).lower())
                self.send(page.encode(),content_type="text/html; charset=utf-8");return None
            if path=="/favicon.svg":
                self.send(b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64"><rect x="2" y="2" width="60" height="60" rx="14" fill="#101d2b" stroke="#b99557" stroke-width="3"/><path d="M32 7 53 19 48 43 32 57 16 43 11 19Z" fill="#63d7d1"/><path d="M32 14 45 31 32 50 19 31Z" fill="#112b36"/></svg>',content_type="image/svg+xml");return None
            if path=="/api/config":return {"serverKey":bool(api_key()),"keySource":"saved" if api_key() else "none"}
            if path=="/api/notes":return {"notes":[{"id":i,"note":n} for i,n in records("notes").items()]}
            if path=="/api/cache":return {"snapshots":[{"id":a["id"],"platform":a["platform"],"requestedRiot":a["riot"],"data":a} for a in records("account").values() if a.get("updated")]}
            if path=="/api/inventory":return {"inventories":records("inventory"),"lockfile":get_setting("lockfile")}
            if path=="/api/roster":return {"accounts":list(records("account").values())}
            raise APIError("Not found",404)
        b=self.body();id=b.get("id")
        if path=="/api/import":return {"count":import_setup(b)}
        if path=="/api/key":
            if b.get("useDefault"):return {"serverKey":bool(api_key()),"keySource":"saved"}
            key=b.get("key","")
            if not isinstance(key,str) or not re.fullmatch(r"RGAPI-[A-Za-z0-9-]{15,150}",key.strip()):raise APIError("Enter a valid Riot API key.")
            key=key.strip()
            try:riot("sg2","/lol/league/v4/challengerleagues/by-queue/RANKED_SOLO_5x5",key)
            except APIError as e:
                if e.status in (401,403):raise
            v=read_vault();v["key"]=key;save_vault(v);return {"serverKey":True,"keySource":"saved"}
        if path=="/api/collection-settings":
            p=b.get("lockfile","")
            if not isinstance(p,str) or len(p)>1000:raise APIError("Invalid lockfile path.")
            # Only local filesystem paths, not network shares.
            if p.startswith(("\\\\","//")):raise APIError("Use a local League install path.")
            set_setting("lockfile",p.strip().strip('"'));return {"ok":True}
        if path=="/api/collection-sync":return sync_inventory()
        if path=="/api/roster":
            if b.get("action")=="remove":
                if not valid_id(id):raise APIError("Invalid account.")
                with DB_LOCK, closing(db()) as c,c:
                    for table in ("account","notes","inventory"):c.execute(f"DELETE FROM {table} WHERE id=?",(id,))
                v=read_vault();v["logins"].pop(id,None);save_vault(v);return {"ok":True}
            a=normalize_account(b.get("account"));old=records("account").get(a["id"])
            if old and (old["riot"]!=a["riot"] or old["platform"]!=a["platform"]):
                # Explicit relink: don't silently mix accounts, their inventory or rank history.
                with DB_LOCK, closing(db()) as c,c:c.execute("DELETE FROM inventory WHERE id=?",(a["id"],))
                a={k:a[k] for k in ("id","riot","platform","label") if k in a}
            elif old:a={**old,"label":a.get("label","")}
            set_record("account",a["id"],a);return {"account":a}
        if not valid_id(id) or id not in records("account"):raise APIError("Unknown account",404)
        if path=="/api/stats":return sync_account(id,bool(b.get("detail")),False)
        if path=="/api/notes":
            n=b.get("note")
            if not isinstance(n,str) or len(n)>2000:raise APIError("Note must be at most 2,000 characters.")
            set_record("notes",id,n.strip());return {"id":id,"note":n.strip()}
        if path=="/api/login":
            v=read_vault(); login=v["logins"].get(id)
            if not login:raise APIError("No saved login; import your website setup or add one in the Login dialog.",404)
            return login
        if path=="/api/login-save":
            user=b.get("username");pw=b.get("password")
            if not isinstance(user,str) or not isinstance(pw,str) or not user or not pw or len(user)>300 or len(pw)>300:raise APIError("Username and password required.")
            v=read_vault();v["logins"][id]={"username":user,"password":pw};save_vault(v);return {"ok":True}
        if path=="/api/lp":
            delta=b.get("delta")
            if type(delta)!=int or delta==0 or abs(delta)>100:raise APIError("Enter a nonzero whole LP change (±100).")
            a=records("account")[id];a["events"]=(a.get("events",[])+[{"time":now(),"delta":delta,"source":"manual"}])[-300:];set_record("account",id,a);return {"account":a}
        raise APIError("Not found",404)

def main():
    DATA.mkdir(parents=True,exist_ok=True)
    if sys.platform!="win32":print("Windows is required for saving credentials. Running development UI only.")
    with closing(db()):pass
    server=ThreadingHTTPServer(("127.0.0.1",PORT),Handler)
    threading.Thread(target=background,daemon=True).start()
    threading.Thread(target=active_background,daemon=True).start()
    url=f"http://{HOST}/launch?token={LAUNCH}"
    print("Rift Ledger is running locally. Keep this window open while tracking; Ctrl+C stops it.")
    webbrowser.open(url)
    try:server.serve_forever()
    except KeyboardInterrupt:pass
    finally:server.server_close()
if __name__=="__main__":main()
