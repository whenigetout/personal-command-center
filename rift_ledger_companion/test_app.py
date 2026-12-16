import json, tempfile, unittest
from pathlib import Path
from unittest.mock import patch
import app

def rank(lp,w,l,tier="PLATINUM",division="II"):
    return {"tier":tier,"division":division,"lp":lp,"w":w,"l":l}
def game(id,win=True,time=100):
    return {"id":id,"win":win,"time":time,"remake":False}
class FakeClient:
    def get(self,path):
        if path.endswith("/champions"):return [
            {"id":39,"name":"Irelia","alias":"Irelia","skins":[
                {"id":39000,"name":"Base","isBase":True,"ownership":{"owned":True}},
                {"id":39001,"name":"Skin A","ownership":{"owned":True},"chromas":[{"id":11,"name":"Ruby","ownership":{"owned":True},"colors":["#aa0000"]},{"id":12,"name":"Blue","ownership":{"owned":False}}]},
                {"id":39002,"name":"Skin B","ownership":{"owned":True},"hasChromas":True},
                {"id":39003,"name":"Unowned","ownership":{"owned":False}},
                {"id":39004,"name":"Rental","ownership":{"owned":True,"rental":{"rented":True}}}]}]
        if path.endswith("/39002/chromas"):raise app.APIError("Unavailable",404)
        raise AssertionError(path)
class Tests(unittest.TestCase):
    def test_observes_only_one_match(self):
        before={"rank":rank(45,10,8),"games":[game("SG2_1")]}
        after={"rank":rank(70,11,8),"games":[game("SG2_2",time=200),game("SG2_1")],"updated":200}
        events,_=app.observe(before,after,[],[])
        self.assertEqual(events[0]["delta"],25);self.assertEqual(events[0]["matchId"],"SG2_2")
        after["rank"]=rank(90,12,8)
        self.assertEqual(app.observe(before,after,[],[])[0],[])
    def test_demotion_arithmetic(self):
        a={"rank":rank(5,10,8),"games":[game("SG2_1")]}
        b={"rank":rank(80,10,9,division="III"),"games":[game("SG2_2",False,200),game("SG2_1")],"updated":200}
        self.assertEqual(app.observe(a,b,[],[])[0][0]["delta"],-25)
    def test_empty_or_ambiguous_no_lp(self):
        a={"rank":rank(10,10,8),"games":[]}
        b={"rank":rank(35,11,8),"games":[game("SG2_2")],"updated":200}
        self.assertEqual(app.observe(a,b,[],[])[0],[])
    def test_owned_skin_and_chroma(self):
        result=app.collect_inventory(FakeClient(),{"summonerId":123,"gameName":"Test","tagLine":"T"})
        self.assertEqual([s["id"] for s in result["skins"]],[39001,39002])
        self.assertEqual(result["skins"][0]["chromas"][0]["name"],"Ruby")
        self.assertTrue(result["skins"][0]["chromaKnown"])
        self.assertFalse(result["skins"][1]["chromaKnown"])
    def test_identity(self):
        accounts={"a":{"id":"a","riot":"Test#T","puuid":"one"},"b":{"id":"b","riot":"Other#T"}}
        self.assertEqual(app.resolve_account({"puuid":"one","gameName":"Changed","tagLine":"T"},accounts)["id"],"a")
        with self.assertRaises(app.APIError):app.resolve_account({"puuid":"two","gameName":"Test","tagLine":"T"},accounts)
    def test_sqlite_import_and_storage(self):
        with tempfile.TemporaryDirectory() as t, patch.object(app,"DATA",Path(t)), patch.object(app,"read_vault",return_value={"key":"","logins":{}}),patch.object(app,"save_vault") as save:
            setup={"format":"rift-ledger-desktop-v1","accounts":[{"id":"a","riot":"Test#T","platform":"sg2","label":"Test"}],"key":"RGAPI-abcdefghijklmnop","notes":{"a":"Note"},"logins":{"a":{"username":"example","password":"example"}}}
            self.assertEqual(app.import_setup(setup),1)
            self.assertEqual(app.records("account")["a"]["riot"],"Test#T")
            self.assertEqual(app.records("notes")["a"],"Note")
            self.assertEqual(save.call_args.args[0]["logins"]["a"]["username"],"example")
            self.assertFalse("example" in (Path(t)/"ledger.sqlite3").read_bytes().decode("latin1"))
    def test_local_rank_format(self):
        self.assertEqual(app.local_rank({"tier":"PLATINUM","division":"II","leaguePoints":42,"wins":11,"losses":8}),rank(42,11,8))
        self.assertIsNone(app.local_rank({"tier":"NONE"}))
    def test_local_lockfile_only(self):
        with tempfile.TemporaryDirectory() as t:
            p=Path(t)/"lockfile";p.write_text("LeagueClient:123:5000:ephemeral:https")
            c=app.LocalClient(p)
            self.assertEqual(c.port,5000)
            with self.assertRaises(app.APIError):c.get("https://remote.example")
if __name__=="__main__":unittest.main()
