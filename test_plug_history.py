import asyncio
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import patch
from types import SimpleNamespace
import plug_history as h
import import_history as files


class HistoryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        db = patch.object(h,"DB",Path(self.tmp.name)/"history.db")
        db.start()
        self.addCleanup(db.stop)

    def test_incomplete_missing_and_zero(self):
        reply = dict(interval=5,start_timestamp=0,data=[0,-1,None,7,12])
        self.assertEqual(h.parse(reply,h.POWER,0,1500,1270),[(300,0,0),(300,900,7)])
        with self.assertRaises(ValueError):
            h.parse(reply,h.POWER,300,1500,1800)

    def test_reconciliation(self):
        samples = [(t,None,100,None) for t in range(0,1801,3)]
        for _ in range(2):
            h.save("A",[(3600,0,100),(300,300,100),(300,2100,0)])
        h.save("A",[(3600,0,999)],"export")
        history=h.read("A",0,3600,samples,10)
        self.assertAlmostEqual(history["added_wh"],50)
        self.assertEqual(history["recovered_s"],1800)
        self.assertEqual(history["points"],[[2100000,0]])
        self.assertEqual(h.read("A",0,3500,samples,10)["added_wh"],0)
        self.assertFalse(h.read("B",0,3600,[],10))
        h.save("A",[(3600,0,0)])
        self.assertEqual(h.read("A",0,3600,samples,10)["added_wh"],0)

    def test_wake(self):
        calls=[]
        async def query(payload):
            method,params=next(iter(payload.items()))
            calls.append(method)
            return {method:dict(**params,local_time=datetime.now().isoformat(),data=[1]*144)}
        device=SimpleNamespace(protocol=SimpleNamespace(query=query))
        self.assertTrue(asyncio.run(h.sync(device,"A",time.time()-70000)))
        self.assertEqual(calls,[h.ENERGY,h.POWER,h.POWER])

    def test_exports(self):
        import openpyxl
        path=Path(self.tmp.name)
        ts=datetime(2026,1,1,8)
        book=openpyxl.Workbook()
        book.active.append(["Timestamp","Energy"])
        book.active.append([ts,.04])
        book.save(path/"export.xlsx")
        (path/"export.csv").write_text("Timestamp,Energy\n2026-01-01 08:00,0.04\n")
        for ext in ("csv","xlsx"):
            rows=files.records(path/("export."+ext),"Sheet")
            result=files.decode(rows,"kWh",1,2,1,None,ts.timestamp()+3600)
            self.assertEqual(result,[(3600,int(ts.timestamp()),40)])


if __name__=="__main__":
    unittest.main()
